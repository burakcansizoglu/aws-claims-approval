variable "context_arn" {
  type    = string
  default = ""
}
locals {
  account = data.aws_caller_identity.here.account_id
  service = "arn:aws:bedrock-agentcore:${var.region}:${local.account}"
}
resource "aws_iam_role" "lambda" {
  for_each           = toset(["tools", "portal", "dispatch"])
  name               = "${var.prefix}-${each.key}"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }] })
}
resource "aws_iam_role" "agent" {
  name = "${var.prefix}-agent"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "bedrock-agentcore.amazonaws.com" }, Action = "sts:AssumeRole",
  Condition = { StringEquals = { "aws:SourceAccount" = local.account }, ArnLike = { "aws:SourceArn" = "${local.service}:runtime/${var.prefix}-*" } } }] })
}
resource "aws_cloudformation_stack" "identity" {
  name         = "${var.prefix}-identity"
  capabilities = ["CAPABILITY_NAMED_IAM"]
  template_body = jsonencode({
    Resources = {
      Issuer = { Type = "AWS::IAM::WorkloadIdentityProvider", Properties = {
        ProviderName = var.prefix, Scheme = "SPIFFE", ResourceScope = "ACCOUNT", WorkloadIdentityDomain = "${var.prefix}.aws.internal"
      } }
      Template = { Type = "AWS::IAM::WorkloadIdentityTemplate", Properties = {
        TemplateDefinition = { TemplateDefinitionArn = "arn:aws:iam::aws:workload-identity-template-definition/bedrock-agentcore.amazonaws.com/runtime/account-provider-default:1",
        ReplacementValues = { Name = { Values = [var.prefix] }, WorkloadIdentityProviderArn = { Values = [{ "Fn::GetAtt" = ["Issuer", "Arn"] }] } } }
      } }
    }
    Outputs = { Issuer = { Value = { "Fn::GetAtt" = ["Issuer", "Arn"] } }, Template = { Value = { "Fn::GetAtt" = ["Template", "Arn"] } } }
  })
}
module "data" {
  source         = "./data"
  prefix         = var.prefix
  region         = var.region
  tool_role_name = aws_iam_role.lambda["tools"].name
  tool_role_arn  = aws_iam_role.lambda["tools"].arn
  context_arn    = var.context_arn
}
module "knowledge" {
  source          = "./knowledge"
  prefix          = var.prefix
  region          = var.region
  agent_role_name = aws_iam_role.agent.name
}
output "context_config" { value = module.data.context_config }
output "knowledge" { value = module.knowledge }
output "prefix" { value = var.prefix }
resource "aws_dynamodb_table" "store" {
  for_each     = toset(["cases", "decisions", "ledger", "evidence"])
  name         = "${var.prefix}-${each.key}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "claim_id"
  attribute {
    name = "claim_id"
    type = "S"
  }
}
resource "aws_cognito_user_pool" "staff" {
  name = "${var.prefix}-staff"
  admin_create_user_config { allow_admin_create_user_only = true }
  password_policy {
    minimum_length    = 20
    require_lowercase = true
    require_uppercase = true
    require_numbers   = true
    require_symbols   = true
  }
}
resource "aws_cognito_user_pool_client" "staff" {
  name                          = "claims-portal"
  user_pool_id                  = aws_cognito_user_pool.staff.id
  generate_secret               = false
  explicit_auth_flows           = ["ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors = "ENABLED"
  id_token_validity             = 15
  access_token_validity         = 15
  token_validity_units {
    id_token     = "minutes"
    access_token = "minutes"
  }
}
resource "aws_cognito_user_group" "role" {
  for_each     = toset(["analyst", "manager"])
  name         = each.key
  user_pool_id = aws_cognito_user_pool.staff.id
}
resource "aws_cognito_user" "staff" {
  for_each       = aws_cognito_user_group.role
  username       = each.key
  user_pool_id   = aws_cognito_user_pool.staff.id
  message_action = "SUPPRESS"
}
resource "aws_cognito_user_in_group" "staff" {
  for_each     = aws_cognito_user.staff
  username     = each.value.username
  group_name   = each.key
  user_pool_id = aws_cognito_user_pool.staff.id
}
output "auth" { value = { pool = aws_cognito_user_pool.staff.id, client = aws_cognito_user_pool_client.staff.id, region = var.region } }
