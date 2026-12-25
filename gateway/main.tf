terraform {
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
    condition     = can(regex("^[a-z][a-z0-9-]{1,34}$", var.prefix))
    error_message = "Use a short lowercase lab name starting with a letter."
  }
}
variable "region" { type = string }
variable "agent_role_arn" { type = string }
variable "tool_lambda_arn" { type = string }

data "aws_caller_identity" "current" {}

locals {
  account      = data.aws_caller_identity.current.account_id
  service_arn  = "arn:aws:bedrock-agentcore:${var.region}:${local.account}"
  directory    = "${local.service_arn}:workload-identity-directory/default"
  gateway_name = "${var.prefix}-mcp"
  principal    = "arn:aws:sts::${local.account}:assumed-role/${basename(var.agent_role_arn)}"
  tools = {
    get_claim_schema         = "Read the authorized fields for a synthetic claim"
    run_governed_query       = "Run a fixed query for this claim under the data access role"
    issue_payout             = "Write a simulated ledger entry after all checks"
    request_manager_approval = "Queue an unresolved claim for manager review"
    record_approval          = "Check a saved manager decision for this exact claim and amount"
  }
}

resource "aws_bedrockagentcore_policy_engine" "claims" {
  name        = "${replace(var.prefix, "-", "_")}_claims"
  description = "Human review of synthetic water damage claims"
}

resource "aws_iam_role" "gateway" {
  name = "${var.prefix}-gateway"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "bedrock-agentcore.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account }
        ArnLike      = { "aws:SourceArn" = "${local.service_arn}:gateway/${local.gateway_name}-*" }
      }
    }]
  })
}

# The Gateway ID suffix does not exist until AWS creates the gateway.
resource "aws_iam_role_policy" "gateway" {
  role = aws_iam_role.gateway.id
  name = "InvokeClaimToolsAndEvaluate"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["bedrock-agentcore:GetPolicyEngine"]
        Resource = aws_bedrockagentcore_policy_engine.claims.policy_engine_arn
      },
      {
        Effect = "Allow"
        Action = ["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions"]
        Resource = [
          aws_bedrockagentcore_policy_engine.claims.policy_engine_arn,
          "${local.service_arn}:gateway/${local.gateway_name}-*"
        ]
      },
      {
        Effect = "Allow"
        Action = ["bedrock-agentcore:GetWorkloadAccessToken"]
        Resource = [
          local.directory,
          "${local.directory}/workload-identity/${local.gateway_name}-*"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = var.tool_lambda_arn
      }
    ]
  })
}

resource "aws_bedrockagentcore_gateway" "claims" {
  name            = local.gateway_name
  description     = "MCP tools for the synthetic claims lab"
  authorizer_type = "AWS_IAM"
  protocol_type   = "MCP"
  role_arn        = aws_iam_role.gateway.arn

  policy_engine_configuration {
    arn  = aws_bedrockagentcore_policy_engine.claims.policy_engine_arn
    mode = "ENFORCE"
  }
  depends_on = [aws_iam_role_policy.gateway]
}

resource "aws_bedrockagentcore_gateway_target" "claims" {
  name               = "Claims"
  gateway_identifier = aws_bedrockagentcore_gateway.claims.gateway_id
  credential_provider_configuration {
    gateway_iam_role {}
  }
  target_configuration {
    mcp {
      lambda {
        lambda_arn = var.tool_lambda_arn
        tool_schema {
          dynamic "inline_payload" {
            for_each = local.tools
            content {
              name        = inline_payload.key
              description = inline_payload.value
              input_schema {
                type = "object"
                property {
                  name     = "claim_id"
                  type     = "string"
                  required = true
                }
                property {
                  name     = "amount_cents"
                  type     = "integer"
                  required = true
                }
              }
              dynamic "output_schema" {
                for_each = inline_payload.key == "record_approval" ? [1] : []
                content {
                  type = "object"
                  property {
                    name     = "approved"
                    type     = "boolean"
                    required = true
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

# Explicit allowlist. record_approval only reads the manager's stored decision.
resource "aws_bedrockagentcore_policy" "support" {
  policy_engine_id = aws_bedrockagentcore_policy_engine.claims.policy_engine_id
  name             = "ReadAndEscalate"
  validation_mode  = "FAIL_ON_ANY_FINDINGS"
  definition {
    cedar {
      statement = <<-CEDAR
        permit(
          principal == AgentCore::IamEntity::"${local.principal}",
          action in [
            AgentCore::Action::"Claims___get_claim_schema",
            AgentCore::Action::"Claims___run_governed_query",
            AgentCore::Action::"Claims___request_manager_approval",
            AgentCore::Action::"Claims___record_approval"
          ],
          resource == AgentCore::Gateway::"${aws_bedrockagentcore_gateway.claims.gateway_arn}"
        );
      CEDAR
    }
  }
  depends_on = [aws_bedrockagentcore_gateway_target.claims]
}

resource "aws_bedrockagentcore_policy" "small" {
  policy_engine_id = aws_bedrockagentcore_policy_engine.claims.policy_engine_id
  name             = "WithinAutomaticLimit"
  validation_mode  = "FAIL_ON_ANY_FINDINGS"
  definition {
    cedar {
      statement = <<-CEDAR
        permit(
          principal == AgentCore::IamEntity::"${local.principal}",
          action == AgentCore::Action::"Claims___issue_payout",
          resource == AgentCore::Gateway::"${aws_bedrockagentcore_gateway.claims.gateway_arn}"
        )
        when { context.input.amount_cents > 0 && context.input.amount_cents <= 250000 };
      CEDAR
    }
  }
  depends_on = [aws_bedrockagentcore_policy.support]
}

# hashicorp/aws 6.75 exposes only definition.cedar. CloudFormation supports
# Definition.Policy for temporal Dogwood. Terraform owns this stack's lifecycle.
resource "aws_cloudformation_stack" "temporal" {
  name = "${var.prefix}-temporal"
  template_body = jsonencode({
    AWSTemplateFormatVersion = "2010-09-09"
    Resources = {
      VerifiedApproval = {
        Type = "AWS::BedrockAgentCore::Policy"
        Properties = {
          PolicyEngineId  = aws_bedrockagentcore_policy_engine.claims.policy_engine_id
          Name            = "VerifiedApproval"
          ValidationMode  = "FAIL_ON_ANY_FINDINGS"
          EnforcementMode = "ACTIVE"
          Definition = {
            Policy = {
              Statement = templatefile("${path.module}/verified-approval.dw.tftpl", {
                principal = local.principal
                gateway   = aws_bedrockagentcore_gateway.claims.gateway_arn
              })
            }
          }
        }
      }
    }
  })
  depends_on = [aws_bedrockagentcore_policy.small]
}

output "gateway_arn" { value = aws_bedrockagentcore_gateway.claims.gateway_arn }
output "gateway_id" { value = aws_bedrockagentcore_gateway.claims.gateway_id }
output "gateway_url" {
  value      = aws_bedrockagentcore_gateway.claims.gateway_url
  depends_on = [aws_cloudformation_stack.temporal]
}
output "policy_engine_id" { value = aws_bedrockagentcore_policy_engine.claims.policy_engine_id }
output "policy_engine_arn" { value = aws_bedrockagentcore_policy_engine.claims.policy_engine_arn }
