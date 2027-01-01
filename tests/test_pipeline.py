"""Static checks on the workflow and the deploy role. Nothing here talks to AWS."""

import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "deploy.yml").read_text())["jobs"]
MAIN_TF = (ROOT / "infra" / "main.tf").read_text()


def block(header):
    """Body of the Terraform block that starts with `header`, found by matching braces."""
    start = MAIN_TF.index(header + " {") + len(header) + 2
    depth, end = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(MAIN_TF[end], 0)
        end += 1
    return MAIN_TF[start : end - 1]


def policy_statements(document):
    """The statement blocks of `data "aws_iam_policy_document" "<document>"`, by sid."""
    body = block(f'data "aws_iam_policy_document" "{document}"')
    statements, position = {}, 0
    while (found := body.find("statement {", position)) != -1:
        start = found + len("statement {")
        depth, end = 1, start
        while depth:
            depth += {"{": 1, "}": -1}.get(body[end], 0)
            end += 1
        statement = body[start : end - 1]
        sid = re.search(r'sid\s*=\s*"(\w+)"', statement)
        statements[sid.group(1) if sid else f"statement-{len(statements)}"] = statement
        position = end
    return statements


def grants(statement):
    """(actions, resources) of one policy statement, as sets of the text written in main.tf."""
    actions = re.findall(r'"([^"]+)"', re.search(r"actions\s*=\s*\[(.*?)\]", statement, re.S).group(1))
    resources = re.search(r"resources\s*=\s*\[(.*?)\]", statement, re.S).group(1).split(",")
    return set(actions), {resource.strip() for resource in resources if resource.strip()}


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


def test_a_failed_release_is_rolled_back_by_ecs():
    service = block('resource "aws_ecs_service" "app"')

    assert re.search(r"deployment_circuit_breaker\s*\{[^}]*enable\s*=\s*true", service)
    assert re.search(r"deployment_circuit_breaker\s*\{[^}]*rollback\s*=\s*true", service)
    assert re.search(r"deployment_minimum_healthy_percent\s*=\s*100\b", service), "old tasks must keep serving"


def test_the_workflow_fails_when_ecs_rolled_the_release_back():
    steps = JOBS["deploy"]["steps"]
    deploy = next(i for i, step in enumerate(steps) if "amazon-ecs-deploy-task-definition" in step.get("uses", ""))
    check = steps[deploy + 1]

    assert steps[deploy]["with"]["wait-for-service-stability"] is True
    assert "describe-services" in check["run"]
    assert "steps.deploy.outputs.task-definition-arn" in check["env"]["EXPECTED_TASK_DEFINITION"]
    assert re.search(r'!=\s*"\$EXPECTED_TASK_DEFINITION"', check["run"])
    assert "exit 1" in check["run"]
    for step in (steps[deploy], check):
        assert "continue-on-error" not in step and "if" not in step, step["name"]
    assert "continue-on-error" not in JOBS["deploy"]


def test_only_the_main_branch_of_this_repository_can_assume_the_deploy_role():
    subject = re.search(r'github_subject\s*=\s*"([^"]+)"', MAIN_TF).group(1)
    trust = block('data "aws_iam_policy_document" "github_assume_role"')

    assert len(re.findall(r"\bstatement\s*\{", trust)) == 1, "a second statement could trust another branch"
    assert subject.endswith(":ref:refs/heads/main") and "*" not in subject
    assert "${var.github_owner_id}" in subject and "${var.github_repository_id}" in subject
    assert 'actions = ["sts:AssumeRoleWithWebIdentity"]' in trust
    for claim in ("sub", "aud"):
        condition = re.search(rf'condition\s*\{{[^}}]*token\.actions\.githubusercontent\.com:{claim}"[^}}]*\}}', trust)
        assert condition and 'test     = "StringEquals"' in condition.group(0)
    assert 'values   = ["sts.amazonaws.com"]' in trust
    assert "values   = [local.github_subject]" in trust


def test_the_deploy_role_can_do_exactly_these_things():
    statements = policy_statements("github_deploy")
    pushing = {
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:CompleteLayerUpload",
        "ecr:InitiateLayerUpload",
        "ecr:PutImage",
        "ecr:UploadLayerPart",
    }

    # The two statements on "*" are ECR and ECS calls that do not accept a resource in an IAM policy.
    assert {sid: grants(body) for sid, body in statements.items()} == {
        "GetEcrAuthorizationToken": ({"ecr:GetAuthorizationToken"}, {'"*"'}),
        "PushImagesToOneRepository": (pushing, {"aws_ecr_repository.app.arn"}),
        "RegisterAndReadTaskDefinitions": ({"ecs:DescribeTaskDefinition", "ecs:RegisterTaskDefinition"}, {'"*"'}),
        "DeployOneService": ({"ecs:DescribeServices", "ecs:UpdateService"}, {"aws_ecs_service.app.id"}),
        "PassOnlyEcsTaskRoles": ({"iam:PassRole"}, {"aws_iam_role.task_execution.arn", "aws_iam_role.task.arn"}),
    }
    assert 'variable = "iam:PassedToService"' in statements["PassOnlyEcsTaskRoles"]
    assert 'values   = ["ecs-tasks.amazonaws.com"]' in statements["PassOnlyEcsTaskRoles"]


def test_containers_accept_traffic_only_from_the_load_balancer():
    app_group = block('resource "aws_security_group" "app"')
    rule = block('resource "aws_vpc_security_group_ingress_rule" "app_from_alb"')
    ingress_rules_for_app = re.findall(
        r'resource "aws_vpc_security_group_ingress_rule" "\w+" \{[^}]*security_group_id\s*=\s*aws_security_group\.app\.id',
        MAIN_TF,
    )

    service = block('resource "aws_ecs_service" "app"')

    assert re.search(r"security_groups\s*=\s*\[aws_security_group\.app\.id\]", service), "the service may attach only the app group"
    assert "ingress" not in app_group
    assert "referenced_security_group_id = aws_security_group.alb.id" in rule
    assert "cidr_ipv4" not in rule and "cidr_ipv6" not in rule
    assert len(ingress_rules_for_app) == 1


def test_old_tasks_drain_quickly_so_releases_and_rollbacks_are_not_held_up():
    target_group = block('resource "aws_lb_target_group" "app"')

    assert re.search(r"^\s*deregistration_delay\s*=\s*30$", target_group, re.MULTILINE)
