"""scripts/rollback_drill.sh with a stand-in AWS CLI that mimics an ECS service."""

import json
import os
import pathlib
import subprocess
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "rollback_drill.sh"
OLD = "arn:aws:ecs:r:1:task-definition/docker-cicd-task:4"
NEW = "arn:aws:ecs:r:1:task-definition/docker-cicd-task:5"
OTHER = "arn:aws:ecs:r:1:task-definition/docker-cicd-task:6"

# After the broken revision is deployed, a "recovers" service shows the failure
# and then the rollback. A "stuck" service stays on the broken revision.
FAKE_AWS = f'''
import json, os, pathlib, sys

arguments = sys.argv[1:]
action = arguments[1]
folder = pathlib.Path(os.environ["FAKE_STATE"])
scenario = os.environ["SCENARIO"]
with (folder / "calls").open("a") as calls:
    calls.write(" ".join(arguments) + "\\n")


def deployment(revision, state, failed=0):
    return {{"taskDefinition": revision, "rolloutState": state, "failedTasks": failed}}


if action == "describe-services":
    counter = folder / "polls"
    deployed = (folder / "deployed").exists()
    polls = int(counter.read_text()) if counter.exists() else 0
    if deployed:
        counter.write_text(str(polls + 1))
    current, deployments = "{OLD}", [deployment("{OLD}", "COMPLETED")]
    if scenario == "stale":
        polls -= 1  # the first answer after the update still shows the old state
    if deployed and (scenario == "stuck" or polls == 0):
        current = "{NEW}"
        deployments = [deployment("{NEW}", "IN_PROGRESS", 1), deployment("{OLD}", "COMPLETED")]
    elif deployed and polls == 1:
        deployments = [deployment("{OLD}", "IN_PROGRESS"), deployment("{NEW}", "FAILED", 3)]
    if scenario == "mid-deployment":
        deployments = deployments * 2
    if scenario == "unfinished":
        deployments = [deployment("{OLD}", "IN_PROGRESS")]
    if scenario == "taken-over" and deployed and polls >= 1:
        current, deployments = "{OTHER}", [deployment("{OTHER}", "IN_PROGRESS")]
    print(json.dumps({{"services": [{{
        "status": "ACTIVE", "desiredCount": 2, "runningCount": 2, "taskDefinition": current,
        "deployments": deployments,
        "deploymentConfiguration": {{"deploymentCircuitBreaker": {{
            "enable": True, "rollback": scenario != "no-rollback"}}}},
        "events": [{{"createdAt": "2026-01-01T00:00:00Z", "message": "sample service event"}}],
    }}]}}))
elif action == "describe-task-definition":
    print(json.dumps({{"taskDefinitionArn": "{OLD}", "revision": 4, "family": "docker-cicd-task",
                       "containerDefinitions": [{{"name": "web", "image": "repo:good"}}]}}))
elif action == "register-task-definition":
    source = arguments[arguments.index("--cli-input-json") + 1].removeprefix("file://")
    (folder / "registered.json").write_text(pathlib.Path(source).read_text())
    print("{NEW}")
elif action == "update-service" and arguments[-1] == "{NEW}":
    (folder / "deployed").touch()
'''


@pytest.fixture
def drill(tmp_path):
    fake = tmp_path / "aws"
    fake.write_text(f"#!{sys.executable}\n{FAKE_AWS}")
    fake.chmod(0o755)

    def run(scenario, *arguments, timeout="30"):
        environment = {
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(tmp_path),
            "SCENARIO": scenario,
            "POLL_SECONDS": "0",
            "TIMEOUT_SECONDS": timeout,
            "NO_PROXY": "127.0.0.1",
            "no_proxy": "127.0.0.1",
            "EVIDENCE_FILE": str(tmp_path / "evidence.md"),
        }
        result = subprocess.run(
            ["bash", str(SCRIPT), *arguments], env=environment, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=60,
        )
        calls = (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""
        evidence = tmp_path / "evidence.md"
        return result, calls, evidence.read_text() if evidence.exists() else None

    run.folder = tmp_path
    return run


def test_records_the_failure_and_the_rollback(drill):
    result, calls, evidence = drill("recovers", "--yes")

    assert result.returncode == 0, result.stderr
    assert "- Result: ECS rolled back to the previous revision." in evidence
    assert "FAILED while polling: true" in evidence
    assert "broken=FAILED failedTasks=3" in evidence
    assert "sample service event" in evidence
    assert f"deregister-task-definition --task-definition {NEW}" in calls
    assert f"--task-definition {OLD}\necs deregister" not in calls, "ECS did the rollback, not the script"
    registered = json.loads((drill.folder / "registered.json").read_text())
    assert registered["containerDefinitions"][0]["image"] == "repo:good-missing"
    assert "revision" not in registered


def test_an_out_of_date_first_answer_is_not_reported_as_a_rollback(drill):
    result, _, evidence = drill("stale", "--yes")

    assert result.returncode == 0, result.stderr
    assert "broken=FAILED failedTasks=3" in evidence


def test_counts_failed_health_checks(drill):
    _, _, evidence = drill("recovers", "--yes", "--url", "http://127.0.0.1:9/")

    assert "on http://127.0.0.1:9 during the drill: 3, not returning 200: 3" in evidence


def test_restores_the_previous_revision_if_ecs_does_not(drill):
    result, calls, evidence = drill("stuck", "--yes", timeout="1")

    assert result.returncode != 0
    assert "Rollback was not confirmed. The script asked ECS to restore" in evidence
    assert f"--task-definition {OLD}\necs deregister" in calls


def test_never_overwrites_a_release_made_during_the_drill(drill):
    result, calls, evidence = drill("taken-over", "--yes", timeout="1")

    assert result.returncode != 0
    assert "Another release took over" in evidence
    updates = [line for line in calls.splitlines() if line.startswith("ecs update-service")]
    assert [line.split()[-1] for line in updates] == [NEW]


@pytest.mark.parametrize("scenario", ["no-rollback", "mid-deployment", "unfinished"])
def test_refuses_to_start_on_an_unsafe_service(drill, scenario):
    result, calls, evidence = drill(scenario, "--yes")

    assert result.returncode == 1
    assert "Not starting" in result.stderr
    assert "register-task-definition" not in calls and "update-service" not in calls
    assert evidence is None


def test_changes_nothing_without_confirmation(drill):
    result, calls, evidence = drill("recovers")

    assert result.returncode == 1
    assert "Nothing was changed" in result.stderr
    assert "register-task-definition" not in calls and "update-service" not in calls
