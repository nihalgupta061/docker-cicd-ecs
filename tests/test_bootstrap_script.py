"""scripts/bootstrap.sh with stand-ins for terraform, aws and docker."""

import os
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "bootstrap.sh"
FAKE = """#!/usr/bin/env bash
echo "$(basename "$0") $*" >> "$CALLS"
case "$*" in
  *"output -raw ecr_repository_url") echo "111122223333.dkr.ecr.ap-south-1.amazonaws.com/docker-cicd" ;;
  *"output -raw ecr_repository_name") echo "docker-cicd" ;;
  *"describe-images"*) exit "$IMAGE_MISSING" ;;
esac
"""


@pytest.fixture
def bootstrap(tmp_path):
    for name in ("terraform", "aws", "docker"):
        (tmp_path / name).write_text(FAKE)
        (tmp_path / name).chmod(0o755)
    calls = tmp_path / "calls"

    def run(image_exists):
        environment = {
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "CALLS": str(calls),
            "IMAGE_MISSING": "0" if image_exists else "1",
        }
        subprocess.run(["bash", str(SCRIPT)], env=environment, check=True, capture_output=True)
        return calls.read_text().splitlines()

    return run


def first(calls, text):
    return next(number for number, call in enumerate(calls) if text in call)


def test_creates_the_repository_then_pushes_then_applies_everything(bootstrap):
    calls = bootstrap(image_exists=False)

    assert first(calls, "apply -target=aws_ecr_repository.app") < first(calls, "docker push")
    assert calls[-1] == "terraform -chdir=infra apply"
    assert any("--region ap-south-1" in call for call in calls)


def test_does_not_push_an_image_that_already_exists(bootstrap):
    calls = bootstrap(image_exists=True)

    assert not any(call.startswith("docker") for call in calls)
    assert calls[-1] == "terraform -chdir=infra apply"
