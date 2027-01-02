# Dockerised CI/CD Pipeline on AWS ECS

[![pipeline](https://github.com/nihalgupta061/docker-cicd-ecs/actions/workflows/deploy.yml/badge.svg)](https://github.com/nihalgupta061/docker-cicd-ecs/actions/workflows/deploy.yml)

A GitHub Actions pipeline that tests a Python service, builds its Docker image once, deploys that exact image to Amazon ECS Fargate, and rolls back automatically when a release fails.

```mermaid
flowchart TD
    G[push or pull request to main] --> V[pytest, shellcheck,<br/>docker build, smoke test the container]
    G --> T[terraform fmt and validate]
    V --> D{push to main and<br/>AWS variables set?}
    T --> D
    D -->|yes| O[assume AWS role with OIDC] --> E[push the tested image to ECR] --> R[ECS rolling update]
    R -->|new tasks healthy| L{live URL answers with<br/>the new version?}
    L -->|yes| OK[release complete]
    L -->|no| BACK[restore the previous revision] --> F
    R -->|new tasks keep failing| RB[circuit breaker restores<br/>the previous revision] --> F[workflow fails]
```

**Stack:** Python (Flask, gunicorn), Docker, Bash, GitHub Actions, Terraform, ECR, ECS Fargate, Application Load Balancer, IAM.

## Run it locally

```bash
docker build -t docker-cicd-ecs .
docker run --rm -p 8000:8000 docker-cicd-ecs
# in another terminal
scripts/smoke_test.sh http://localhost:8000
```

`GET /` returns the service name and version; `GET /health` returns `{"status":"ok"}`.

Tests (Bash, `curl` and `jq` needed; use WSL on Windows):

```bash
pip install -r app/requirements-dev.txt
python -m pytest app tests
```

## How a bad release is stopped

| Failure | What stops it |
| --- | --- |
| Tests or shell checks fail, or the container never becomes healthy | The deploy job does not start. |
| New tasks cannot start or keep failing health checks in AWS | ECS deployment circuit breaker restores the previous task definition. |
| ECS rolled back | The workflow compares the active revision with the new one and fails, so the failure is visible. |
| Tasks are healthy, but the load balancer does not serve the new version at `/` | If `APP_URL` is set, the workflow restores the previous revision and fails. |

## Design decisions

| Decision | Why |
| --- | --- |
| Build once, pass the image to the deploy job | What was tested is what ships. |
| OIDC instead of stored AWS keys | Credentials are short-lived; only `main` of this repository can assume the role. |
| Immutable image tags | A tag always means the same image, so rolling back is predictable. |
| 100% minimum healthy, 200% maximum | New tasks start before old ones stop. |
| 30-second connection draining | Short requests; faster releases and rollbacks than the 300-second default. |
| Public subnets for tasks | Avoids NAT Gateway cost; tasks accept traffic only from the load balancer. |
| Terraform ignores the task definition | Applying infrastructure does not replace the current release. |

## Deploy

Prerequisites: Terraform 1.10+, AWS CLI, Docker, and an AWS identity allowed to create the resources in `infra/`. No long-lived AWS keys are stored in GitHub.

1. The example targets `nihalgupta061/docker-cicd-ecs` and already contains its numeric owner and repository IDs. If you fork or rename the repository, update all four GitHub identity fields. Repositories created after July 15, 2026 use immutable OIDC subject claims that include both numeric IDs.
2. Copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and review the GitHub identity values and region. Keep the private tfvars file out of Git.
   If the AWS account already has the `token.actions.githubusercontent.com` IAM OIDC provider, import it into this Terraform state before applying: `terraform import aws_iam_openid_connect_provider.github arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com`.
3. Create ECR, push the first image, then create the service. In Bash, one script does it and shows each Terraform plan before applying:

   ```bash
   scripts/bootstrap.sh
   ```

   On Windows PowerShell, run the steps by hand:

   ```powershell
   cd infra
   terraform init
   terraform apply -target=aws_ecr_repository.app
   cd ..
   $repo = terraform -chdir=infra output -raw ecr_repository_url
   aws ecr get-login-password --region <AWS_REGION> | docker login --username AWS --password-stdin ($repo.Split('/')[0])
   docker build -t "$repo`:bootstrap" .
   docker push "$repo`:bootstrap"
   terraform -chdir=infra apply
   ```

   Terraform uses the `bootstrap` image only to start the service. Later releases are tagged with the commit SHA and run attempt, and tags are immutable.
4. Add these **repository variables** in Settings → Secrets and variables → Actions. Values come from `terraform -chdir=infra output`:

   | Variable | Value |
   | --- | --- |
   | `AWS_REGION` | Terraform region |
   | `AWS_ROLE_ARN` | `github_deploy_role_arn` output |
   | `AWS_ACCOUNT_ID` | `aws_account_id` output |
   | `ECR_REPOSITORY` | `ecr_repository_name` output |
   | `ECS_CLUSTER` | `ecs_cluster_name` output |
   | `ECS_SERVICE` | `ecs_service_name` output |
   | `TASK_DEFINITION` | `ecs_task_definition_family` output |
   | `APP_URL` (optional) | `load_balancer_url` output. Turns on the check of the live service after each release. |

5. Push to `main`. Pull requests run the tests, build and smoke test the image, and check Terraform, but cannot assume the AWS role or deploy. Until all seven repository variables above are set, pushes run CI and skip deployment. Once configured, a push to `main` performs the deployment.

The trust policy is restricted to this repository, its numeric owner/repository IDs, and `main`. If GitHub Actions uses an environment or you change the default branch, update the Terraform trust subject and workflow together.

## Rollback drill

After deploying, one command shows the ECS rollback and records it. It needs Bash, `curl`, `jq`, the AWS CLI with your region configured, and permission to manage the service and task definitions:

```bash
scripts/rollback_drill.sh --url "$(terraform -chdir=infra output -raw load_balancer_url)"
```

The script:

1. refuses to start unless the service is healthy, has finished its last deployment and has circuit-breaker rollback enabled, then asks you to type the service name;
2. deploys a revision that points at a missing image;
3. watches until ECS is back on the previous revision, checking `/health` along the way;
4. writes `rollback-evidence-<time>.md` and deregisters the broken revision.

If the rollback is not confirmed within 20 minutes, or you press Ctrl+C, it asks ECS to restore the previous revision. It changes nothing if another release has taken over, or if it cannot read the service. Set `ECS_CLUSTER` and `ECS_SERVICE` if you changed the default names.

Expected result, not yet observed in this project: after several failed task starts the new deployment is marked `FAILED`, the service returns to the previous revision, and `/health` keeps returning 200. The script has been tested only against a stand-in AWS CLI. Commit the evidence file once you have a real one; it contains your account ID in the revision names.

## Cost and teardown

The load balancer, two Fargate tasks, public IPv4 addresses, Container Insights and logs are billed while they exist.

1. Delete the images in the ECR repository; Terraform will not delete a repository that has images.
2. If you imported an existing GitHub OIDC provider, keep it: `terraform -chdir=infra state rm aws_iam_openid_connect_provider.github`.
3. `terraform -chdir=infra destroy`

## Known limits

- HTTP only. Production needs a domain, an ACM certificate and an HTTPS listener.
- The live check calls `/health` and `/` once, right after the release. Faults that appear later, or on other paths, need CloudWatch deployment alarms.
- Terraform state is local. A team needs a remote, encrypted, locked backend.
- **Not deployed:** nothing has been applied to an AWS account, so the deploy job and rollback have not run against AWS.

## Repository map

- `app/`: Flask service and unit tests.
- `scripts/`: first-time setup, smoke test and rollback drill.
- `tests/`: pipeline and script tests.
- `.github/workflows/deploy.yml`: CI and deployment.
- `infra/`: VPC, load balancer, ECS, ECR and the GitHub OIDC role.
