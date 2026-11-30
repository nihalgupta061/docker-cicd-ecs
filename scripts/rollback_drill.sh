#!/usr/bin/env bash
# Prove that ECS rolls back a failed release: deploy a revision whose image does
# not exist, watch until the service is back on the previous revision, and write
# what was seen to an evidence file. Runs against your real AWS service.
#
#   scripts/rollback_drill.sh [--yes] [--url http://your-load-balancer]
#
# ECS_CLUSTER, ECS_SERVICE, POLL_SECONDS and TIMEOUT_SECONDS override defaults.
set -euo pipefail

cluster="${ECS_CLUSTER:-docker-cicd-cluster}"
service_name="${ECS_SERVICE:-docker-cicd-service}"
poll="${POLL_SECONDS:-15}"
timeout="${TIMEOUT_SECONDS:-1200}"
evidence="${EVIDENCE_FILE:-rollback-evidence-$(date -u +%Y%m%dT%H%M%SZ).md}"
assume_yes=false
url=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes) assume_yes=true ;;
    --url) url="${2:?--url needs a value}"; url="${url%/}"; shift ;;
    *) echo "usage: $0 [--yes] [--url <load-balancer-url>]" >&2; exit 64 ;;
  esac
  shift
done

describe() {
  aws ecs describe-services --cluster "$cluster" --services "$service_name" --output json |
    jq '.services[0]'
}

service="$(describe)"
if ! jq -e '.status == "ACTIVE" and .desiredCount > 0 and .runningCount == .desiredCount
    and (.deployments | length) == 1 and .deployments[0].rolloutState == "COMPLETED"' \
  <<< "$service" > /dev/null; then
  echo "Not starting: $service_name must be active, fully running and finished deploying." >&2
  exit 1
fi
if ! jq -e '.deploymentConfiguration.deploymentCircuitBreaker | .enable and .rollback' \
  <<< "$service" > /dev/null; then
  echo "Not starting: the deployment circuit breaker with rollback is not enabled." >&2
  exit 1
fi
previous="$(jq -r .taskDefinition <<< "$service")"

if [[ "$assume_yes" != true ]]; then
  echo "This starts a deliberately broken deployment on $service_name in $cluster."
  answer=""
  read -r -p "Type the service name to continue: " answer || true
  if [[ "$answer" != "$service_name" ]]; then
    echo "Cancelled. Nothing was changed." >&2
    exit 1
  fi
fi

work="$(mktemp -d)"
broken=""
rolled_back=false
seen_broken=false
seen_failed=false
unhealthy=0
checks=0
log="$work/log"
: > "$log"

finish() {
  status=$?
  trap - EXIT
  if [[ -n "$broken" ]]; then
    result="ECS rolled back to the previous revision."
    if [[ "$rolled_back" != true ]]; then
      result="Rollback was not confirmed."
      # Never overwrite a release that someone made while the drill was running.
      current="$(describe | jq -r .taskDefinition)" || current=""
      if [[ -z "$current" ]]; then
        result+=" The service could not be read, so nothing was changed."
        result+=" If it still uses $broken, set it back to $previous yourself."
      elif [[ "$current" != "$broken" && "$current" != "$previous" ]]; then
        result+=" Another release took over ($current), so nothing was changed."
      elif aws ecs update-service --cluster "$cluster" --service "$service_name" \
        --task-definition "$previous" > /dev/null; then
        result+=" The script asked ECS to restore the previous revision."
      else
        result+=" RESTORING FAILED: set the service back to $previous yourself."
      fi
    fi
    # Keep the broken revision from being used again.
    aws ecs deregister-task-definition --task-definition "$broken" > /dev/null ||
      echo "Could not deregister $broken" >&2
    # shellcheck disable=SC2016  # Markdown code fences, not command substitution.
    {
      echo "# Rollback drill"
      echo
      echo "- Result: $result"
      echo "- Cluster and service: $cluster / $service_name"
      echo "- Previous revision: $previous"
      echo "- Broken revision: $broken"
      echo "- Broken deployment seen as FAILED while polling: $seen_failed"
      if [[ -n "$url" ]]; then
        echo "- Health checks on $url during the drill: $checks, not returning 200: $unhealthy"
      fi
      printf '\n## Observed\n\n```text\n'
      cat "$log"
      printf '```\n\n## Latest ECS service events\n\n```text\n'
      describe | jq -r '.events[:10][]? | "\(.createdAt)  \(.message)"' || echo "unavailable"
      echo '```'
    } > "$evidence"
    echo "$result"
    echo "Evidence written to $evidence"
  fi
  rm -rf "$work"
  exit "$status"
}
trap finish EXIT
trap 'exit 130' INT TERM

aws ecs describe-task-definition --task-definition "$previous" \
  --query taskDefinition --output json |
  jq 'del(.taskDefinitionArn, .revision, .status, .requiresAttributes, .compatibilities,
          .registeredAt, .registeredBy)
      | .containerDefinitions[0].image += "-missing"' > "$work/task-definition.json"
broken="$(aws ecs register-task-definition --cli-input-json "file://$work/task-definition.json" \
  --query taskDefinition.taskDefinitionArn --output text)"
aws ecs update-service --cluster "$cluster" --service "$service_name" \
  --task-definition "$broken" > /dev/null
echo "Started broken deployment $broken. Waiting for ECS to roll it back."

started=$SECONDS
while true; do
  service="$(describe)"
  state="$(jq -r --arg broken "$broken" '
    ([.deployments[] | select(.taskDefinition == $broken)][0]) as $d
    | "service=\(.taskDefinition | split("/") | last) running=\(.runningCount)/\(.desiredCount) broken="
      + (if $d then "\($d.rolloutState) failedTasks=\($d.failedTasks)" else "gone" end)' <<< "$service")"
  if [[ "$state" != *"broken=gone"* ]]; then seen_broken=true; fi
  if [[ "$state" == *"broken=FAILED"* ]]; then seen_failed=true; fi
  if [[ -n "$url" ]]; then
    code="$(curl --silent --output /dev/null --max-time 5 --write-out '%{http_code}' "$url/health" || true)"
    checks=$((checks + 1))
    if [[ "$code" != 200 ]]; then unhealthy=$((unhealthy + 1)); fi
    state+=" health=$code"
  fi
  echo "$(date -u +%H:%M:%SZ)  $state" | tee -a "$log"

  # Until the broken deployment has been seen, "on the previous revision" may
  # only mean that ECS has not shown the update yet.
  if [[ "$seen_broken" == true ]] && jq -e --arg previous "$previous" '
      .taskDefinition == $previous and (.deployments | length) == 1
      and .deployments[0].rolloutState == "COMPLETED" and .runningCount == .desiredCount' \
    <<< "$service" > /dev/null; then
    rolled_back=true
    break
  fi
  if ((SECONDS - started >= timeout)); then
    echo "Gave up after $timeout seconds." >&2
    exit 1
  fi
  sleep "$poll"
done
