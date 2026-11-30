"""Static checks on the workflow and the deploy role. Nothing here talks to AWS."""

import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())["jobs"]
MAIN_TF = (ROOT / "infra" / "main.tf").read_text()


def commands(job):
    return "\n".join(step.get("run", "") for step in JOBS[job]["steps"])


def test_only_a_push_to_main_can_deploy():
    condition = JOBS["deploy"]["if"]

    assert "github.event_name == 'push'" in condition
    assert "github.ref == 'refs/heads/main'" in condition


def test_nothing_deploys_unless_every_check_passes():
    needs = JOBS["deploy"]["needs"]

    assert sorted([needs] if isinstance(needs, str) else needs) == sorted(set(JOBS) - {"deploy"})


def test_deploy_pushes_the_image_that_was_tested():
    assert "docker save" in commands("verify")
    assert "docker load" in commands("deploy")
    assert "docker build" not in commands("deploy")


def test_the_image_is_run_before_it_can_be_deployed():
    assert "scripts/smoke_test.sh" in commands("verify")


def test_release_tells_the_app_its_version():
    render = next(
        step for step in JOBS["deploy"]["steps"] if "amazon-ecs-render-task-definition" in step.get("uses", "")
    )

    assert "APP_VERSION=${{ github.sha }}" in render["with"].get("environment-variables", "")


def test_deployments_do_not_overlap():
    assert JOBS["deploy"].get("concurrency", {}).get("cancel-in-progress") is False


def test_deploy_role_can_complete_an_image_push():
    actions = re.search(r'sid\s*=\s*"PushImagesToOneRepository".*?actions\s*=\s*\[(.*?)\]', MAIN_TF, re.S).group(1)

    assert "ecr:BatchGetImage" in actions
