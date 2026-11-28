output "aws_account_id" {
  description = "AWS account containing this stack."
  value       = data.aws_caller_identity.current.account_id
}

output "ecr_repository_name" {
  description = "Repository name used by the deployment workflow."
  value       = aws_ecr_repository.app.name
}

output "ecr_repository_url" {
  description = "ECR URL used for the one-time bootstrap image."
  value       = aws_ecr_repository.app.repository_url
}

output "ecs_cluster_name" {
  description = "ECS cluster name for GitHub Actions."
  value       = aws_ecs_cluster.main.name
}

output "ecs_service_name" {
  description = "ECS service name for GitHub Actions."
  value       = aws_ecs_service.app.name
}

output "ecs_task_definition_family" {
  description = "Task definition family whose current revision is used as the deployment template."
  value       = aws_ecs_task_definition.app.family
}

output "github_deploy_role_arn" {
  description = "Role assumed by the main-branch GitHub Actions workflow."
  value       = aws_iam_role.github_deploy.arn
}

output "load_balancer_url" {
  description = "Public HTTP URL for the demo service."
  value       = "http://${aws_lb.app.dns_name}"
}

output "oidc_provider_arn" {
  description = "GitHub OIDC provider; import an existing account provider before applying if one already exists."
  value       = aws_iam_openid_connect_provider.github.arn
}
