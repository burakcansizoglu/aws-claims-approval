terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.75.0, < 7.0.0"
    }
  }
}

variable "prefix" {
  type = string
  validation {
    condition     = can(regex("^nxwater[a-z0-9]{6,12}$", var.prefix))
    error_message = "Use nxwater followed by 6–12 random lowercase alphanumerics for this disposable stack."
  }
}
variable "region" {
  type    = string
  default = "eu-west-1"
}
provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = var.prefix, Environment = "synthetic", Owner = "claims-lab", Lifecycle = "ephemeral" }
  }
}
data "aws_caller_identity" "here" {}
