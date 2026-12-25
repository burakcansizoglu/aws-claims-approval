# Optional operator-only view for capturing the two lab console pages.
variable "enable_observer" {
  type    = bool
  default = false
}
locals {
  operator_name = split("/", data.aws_caller_identity.here.arn)[1]
}
data "aws_iam_role" "operator" {
  count = var.enable_observer ? 1 : 0
  name  = local.operator_name
}
resource "aws_iam_role" "observer" {
  count              = var.enable_observer ? 1 : 0
  name               = "${var.prefix}-observer"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { AWS = data.aws_iam_role.operator[0].arn }, Action = "sts:AssumeRole" }] })
}
resource "aws_iam_role_policy" "observer" {
  count = var.enable_observer ? 1 : 0
  role  = aws_iam_role.observer[0].name
  name  = "view-claims"
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["bedrock-agentcore:ListGateways", "bedrock-agentcore:ListPolicyEngines", "bedrock-agentcore:ListAgentRuntimes", "dynamodb:ListTables", "bedrock:ListKnowledgeBases", "cognito-idp:ListUserPools", "lambda:ListFunctions", "glue:GetDatabases", "glue:GetTables"], Resource = "*", Condition = { StringEquals = { "aws:RequestedRegion" = var.region } } },
    { Effect = "Allow", Action = ["bedrock-agentcore:GetPolicy", "bedrock-agentcore:GetPolicyEngine", "bedrock-agentcore:ListPolicies", "bedrock-agentcore:ListGatewayTargets", "bedrock-agentcore:GetGateway", "bedrock-agentcore:GetGatewayTarget", "bedrock-agentcore:GetAgentRuntime", "bedrock-agentcore:ListTagsForResource"], Resource = [module.gateway.policy_engine_arn, "${module.gateway.policy_engine_arn}/*", module.gateway.gateway_arn, "${module.gateway.gateway_arn}/*", local.runtime_pattern] },
    { Effect = "Allow", Action = ["dynamodb:DescribeTable", "dynamodb:Scan", "dynamodb:GetItem", "dynamodb:ListTagsOfResource"], Resource = aws_dynamodb_table.store["ledger"].arn },
    { Effect = "Allow", Action = ["cognito-idp:DescribeUserPool", "cognito-idp:ListUsers", "cognito-idp:ListGroups", "cognito-idp:ListUserPoolClients"], Resource = aws_cognito_user_pool.staff.arn },
    { Effect = "Allow", Action = ["bedrock:GetKnowledgeBase", "bedrock:ListDataSources", "bedrock:ListIngestionJobs", "bedrock:GetDataSource"], Resource = "arn:aws:bedrock:${var.region}:${local.account}:knowledge-base/${module.knowledge.knowledge_base_id}" }
  ] })
}
