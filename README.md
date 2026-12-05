# Dockerized CI/CD Pipeline on AWS ECS

A small Python service with a repeatable build and deployment path: GitHub Actions runs the test suite, builds a Docker image once, smoke tests it, pushes that same image to Amazon ECR, and deploys it to Amazon ECS Fargate behind an Application Load Balancer. ECS health checks and its deployment circuit breaker roll a failed release back to the last completed deployment.

## Architecture

```text
GitHub push to main
  -> tests + Docker build + smoke test of the running container
  -> the tested image, passed to the deploy job as a workflow artifact
  -> GitHub Actions OIDC role (short-lived credentials)
  -> ECR image tagged with the commit SHA
  -> ECS Fargate rolling deployment (APP_VERSION = commit SHA)
  -> ALB health checks / ECS rollback on failed deployment
```

Terraform creates a two-AZ VPC, public ALB and Fargate subnets, ECR repository, ECS cluster/service, log group, and a branch-scoped GitHub OIDC role. The Fargate tasks receive public IPs so the sample avoids NAT Gateway costs; their security group accepts application traffic only from the ALB security group. After the initial apply, GitHub Actions owns the ECS task definition revision; Terraform ignores that field so a later infrastructure apply does not replace a release with the bootstrap image.

## Deploy

Prerequisites: Terraform 1.10+, AWS CLI, Docker, and an AWS identity allowed to create the resources in `infra/`. No long-lived AWS keys are stored in GitHub.

1. The example targets `nihalgupta061/docker-cicd-ecs` and already contains its numeric owner and repository IDs. If you fork or rename the repository, update all four GitHub identity fields. Repositories created after July 15, 2026 use immutable OIDC subject claims that include both numeric IDs.
2. Copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and review the GitHub identity values and region. Keep the private tfvars file out of Git.
   If the AWS account already has the `token.actions.githubusercontent.com` IAM OIDC provider, import it into this Terraform state before applying: `terraform import aws_iam_openid_connect_provider.github arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com`.
3. Bootstrap ECR, build the first image, and then create the service:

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

   In Bash, `scripts/bootstrap.sh` runs the same steps and skips the image push if the tag already exists.

   Terraform uses the `bootstrap` image only to start the initial ECS service. Subsequent workflow deployments use the Git commit SHA plus workflow attempt number as an immutable image tag, so a rerun of the same commit can also be deployed.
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

5. Push to `main`. Pull requests run the tests, build and smoke test the image, and check Terraform, but cannot assume the AWS role or deploy. Until all seven repository variables above are set, pushes run CI and skip deployment. Once configured, a push to `main` performs the deployment.

The trust policy is restricted to this repository, its numeric owner/repository IDs, and `main`. If GitHub Actions uses an environment or you change the default branch, update the Terraform trust subject and workflow together.

## Local development

```bash
python -m venv .venv
python -m pip install -r app/requirements-dev.txt
python -m pytest app tests
docker build -t docker-cicd-ecs .
docker run --rm -p 8000:8000 docker-cicd-ecs
```

Open `http://localhost:8000/` or `http://localhost:8000/health`. From another terminal, `scripts/smoke_test.sh http://localhost:8000` checks health. The tests in `tests/` need Bash, `curl` and `jq`; on Windows, run them in WSL.

## Rollback

Two checks protect a release. The workflow's smoke test stops an image that does not become healthy before it reaches AWS. After deployment starts, the ECS deployment circuit breaker restores the previous task definition if new tasks keep failing, and the workflow then fails because the new revision is not active.

`tests/test_pipeline.py` fails if the circuit breaker or its rollback is switched off, if the workflow stops failing after a rollback, or if the deploy role can be assumed from another branch, can act on another service, or uses wildcard actions.

### Rollback drill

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

## Costs and limits

The ALB and two continuously running Fargate tasks incur ongoing charges. This demo keeps tasks in public subnets to avoid a NAT Gateway, while limiting inbound traffic by security group. For production, use private subnets plus suitable VPC endpoints or NAT, add an authenticated application boundary, and configure a remote encrypted/locked Terraform backend. The initial image push is a one-time bootstrap step; application releases are automated. This folder has not been applied to an AWS account.

## AWS references

- [ECS deployment circuit breaker and rollback](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-circuit-breaker.html)
- [GitHub Actions OIDC subject claims](https://docs.github.com/en/actions/reference/security/oidc)
- [AWS credentials action: OIDC setup and claim scoping](https://github.com/aws-actions/configure-aws-credentials#oidc-configuration)

## Repository map

- `app/`: Flask service and unit tests.
- `scripts/`: first-time setup, smoke test and rollback drill.
- `tests/`: pipeline and script tests.
- `.github/workflows/deploy.yml`: pull-request CI and main-branch deployment.
- `infra/`: VPC, ALB, ECS, ECR, and GitHub OIDC role.
