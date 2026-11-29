#!/usr/bin/env bash
# One-time setup: create the ECR repository, push the first image, create the rest.
# Terraform shows each plan and asks for approval. Safe to run again.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Must match the bootstrap_image_tag Terraform variable.
tag="bootstrap"

terraform -chdir=infra init
terraform -chdir=infra apply -target=aws_ecr_repository.app

repository_url="$(terraform -chdir=infra output -raw ecr_repository_url)"
repository_name="$(terraform -chdir=infra output -raw ecr_repository_name)"
registry="${repository_url%%/*}"
region="$(cut -d. -f4 <<< "$registry")"

# Tags are immutable, so push only if the image is not there yet.
if aws ecr describe-images --region "$region" --repository-name "$repository_name" \
  --image-ids "imageTag=$tag" > /dev/null 2>&1; then
  echo "image $tag already exists in $repository_name"
else
  aws ecr get-login-password --region "$region" |
    docker login --username AWS --password-stdin "$registry"
  # The task definition runs on x86_64, whatever machine builds the image.
  docker build --platform linux/amd64 --tag "$repository_url:$tag" .
  docker push "$repository_url:$tag"
fi

terraform -chdir=infra apply
