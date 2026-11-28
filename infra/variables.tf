variable "aws_region" {
  description = "AWS region for the demo stack."
  type        = string
  default     = "ap-south-1"
}

variable "name_prefix" {
  description = "Short prefix used to name AWS resources."
  type        = string
  default     = "docker-cicd"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,15}$", var.name_prefix))
    error_message = "name_prefix must be 3-16 lowercase letters, digits, or hyphens and start with a letter."
  }
}

variable "environment" {
  description = "Environment tag applied to created resources."
  type        = string
  default     = "demo"
}

variable "github_owner" {
  description = "GitHub user or organization that owns the future repository."
  type        = string
}

variable "github_owner_id" {
  description = "Numeric GitHub user or organization ID used in immutable OIDC claims."
  type        = string

  validation {
    condition     = can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "github_owner_id must be the numeric owner ID shown by GitHub."
  }
}

variable "github_repository" {
  description = "Name of the GitHub repository containing this project."
  type        = string
}

variable "github_repository_id" {
  description = "Numeric GitHub repository ID used in immutable OIDC claims."
  type        = string

  validation {
    condition     = can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "github_repository_id must be the numeric repository ID shown by GitHub."
  }
}

variable "vpc_cidr" {
  description = "IPv4 CIDR for the demo VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "public_subnet_cidrs" {
  description = "Two public subnets, one per availability zone. Fargate tasks use public IPs to avoid NAT Gateway cost."
  type        = list(string)
  default     = ["10.42.1.0/24", "10.42.2.0/24"]

  validation {
    condition     = length(var.public_subnet_cidrs) == 2
    error_message = "Exactly two public subnet CIDRs are required for this multi-AZ demo."
  }
}

variable "desired_count" {
  description = "Number of Fargate tasks kept healthy by the ECS service."
  type        = number
  default     = 2

  validation {
    condition     = var.desired_count >= 2 && var.desired_count <= 10
    error_message = "desired_count must be between 2 and 10."
  }
}

variable "bootstrap_image_tag" {
  description = "Image tag that must already exist in ECR before the first full apply."
  type        = string
  default     = "bootstrap"
}
