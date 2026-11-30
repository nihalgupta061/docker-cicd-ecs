#!/usr/bin/env bash
# Wait for a running service to become healthy, then check the version it reports.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "usage: $0 <base-url> [expected-version]" >&2
  exit 64
fi
base_url="${1%/}"
expected_version="${2:-}"
attempts="${SMOKE_ATTEMPTS:-30}"

curl --fail --silent --show-error --max-time 5 \
  --retry "$attempts" --retry-delay 1 --retry-all-errors \
  "$base_url/health" > /dev/null

if [[ -n "$expected_version" ]]; then
  version="$(curl --fail --silent --show-error --max-time 5 "$base_url/" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["version"])')"
  if [[ "$version" != "$expected_version" ]]; then
    echo "expected version $expected_version, got $version" >&2
    exit 1
  fi
fi

echo "healthy: $base_url"
