resource "aws_s3_bucket" "code" { bucket = "${var.prefix}-code" }
resource "aws_s3_bucket_public_access_block" "code" {
  bucket                  = aws_s3_bucket.code.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_object" "code" {
  bucket      = aws_s3_bucket.code.id
  key         = "agent-${filesha256("build/agent.zip")}.zip"
  source      = "build/agent.zip"
  source_hash = filesha256("build/agent.zip")
  depends_on  = [aws_s3_bucket_public_access_block.code]
  lifecycle { create_before_destroy = true }
}
locals {
  runtime_pattern = "${local.service}:runtime/${var.prefix}-*"
  origin = {
    StringEquals = { "aws:OriginIdentity/Issuer" = aws_cloudformation_stack.identity.outputs.Issuer }
    StringLike   = { "aws:OriginIdentity/Subject" = "spiffe://${var.prefix}.aws.internal/${var.region}/bedrock-agentcore/runtime/${var.prefix}/${var.prefix}-*" }
  }
}
resource "aws_iam_role_policy" "agent" {
  name = "claim-agent"
  role = aws_iam_role.agent.name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "bedrock-agentcore:InvokeGateway", Resource = module.gateway.gateway_arn, Condition = local.origin },
    { Effect = "Allow", Action = "sts:GetWebIdentityToken", Resource = "*", Condition = local.origin },
    { Effect = "Allow", Action = "dynamodb:PutItem", Resource = aws_dynamodb_table.store["evidence"].arn, Condition = local.origin },
    { Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.code.arn}/agent-*.zip" },
    { Effect = "Allow", Action = "s3:GetBucketLocation", Resource = aws_s3_bucket.code.arn },
    { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"], Resource = "arn:aws:logs:${var.region}:${local.account}:log-group:/aws/bedrock-agentcore/runtimes/${var.prefix}*" },
    { Effect = "Allow", Action = ["logs:DescribeLogGroups", "xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"], Resource = "*" },
    { Effect = "Allow", Action = "bedrock-agentcore:GetWorkloadAccessToken", Resource = ["${local.service}:workload-identity-directory/default", "${local.service}:workload-identity-directory/default/workload-identity/${var.prefix}*"] }
  ] })
}
# The native Terraform resource cannot bind the preview identity template at creation.
resource "aws_cloudformation_stack" "runtime" {
  name = "${var.prefix}-runtime"
  template_body = jsonencode({
    Resources = { Agent = { Type = "AWS::BedrockAgentCore::Runtime", Properties = {
      AgentRuntimeName            = var.prefix, RoleArn = aws_iam_role.agent.arn, PlatformVersion = "V2",
      WorkloadIdentityTemplateArn = aws_cloudformation_stack.identity.outputs.Template,
      AgentRuntimeArtifact        = { CodeConfiguration = { Runtime = "PYTHON_3_12", Code = { S3 = { Bucket = aws_s3_bucket.code.id, Prefix = aws_s3_object.code.key } }, EntryPoint = ["agent.py"] } },
      NetworkConfiguration        = { NetworkMode = "PUBLIC" }, ProtocolConfiguration = "HTTP",
      LifecycleConfiguration      = { IdleRuntimeSessionTimeout = 120, MaxLifetime = 600 },
      EnvironmentVariables = { GATEWAY_URL = module.gateway.gateway_url, LAB_REGION = var.region, PREFIX = var.prefix,
      KNOWLEDGE_BASE_ID = module.knowledge.knowledge_base_id, MODEL_ID = module.knowledge.model_id, DOCUMENT_BUCKET = module.knowledge.bucket_name },
      Tags = { Project = var.prefix, Lifecycle = "ephemeral" }
    } } }
    Outputs = { Arn = { Value = { "Fn::GetAtt" = ["Agent", "AgentRuntimeArn"] } }, Id = { Value = { "Fn::GetAtt" = ["Agent", "AgentRuntimeId"] } } }
  })
  depends_on = [aws_iam_role_policy.agent]
}
output "runtime" { value = aws_cloudformation_stack.runtime.outputs }
resource "aws_iam_role_policy" "dispatch" {
  name = "run-agent"
  role = aws_iam_role.lambda["dispatch"].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "bedrock-agentcore:InvokeAgentRuntime", Resource = [aws_cloudformation_stack.runtime.outputs.Arn, "${aws_cloudformation_stack.runtime.outputs.Arn}/*"] },
    { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem"], Resource = aws_dynamodb_table.store["cases"].arn },
  { Effect = "Allow", Action = "dynamodb:GetItem", Resource = aws_dynamodb_table.store["ledger"].arn }] })
}
resource "aws_lambda_function" "dispatch" {
  function_name    = "${var.prefix}-dispatch"
  role             = aws_iam_role.lambda["dispatch"].arn
  filename         = "build/dispatch.zip"
  source_code_hash = filebase64sha256("build/dispatch.zip")
  runtime          = "python3.12"
  handler          = "dispatch.handler"
  architectures    = ["arm64"]
  memory_size      = 512
  timeout          = 155
  tracing_config { mode = "Active" }
  environment { variables = { PREFIX = var.prefix, AGENT_ARN = aws_cloudformation_stack.runtime.outputs.Arn } }
  depends_on = [aws_iam_role_policy.logging, aws_iam_role_policy.dispatch]
}
resource "aws_lambda_function_event_invoke_config" "dispatch" {
  function_name                = aws_lambda_function.dispatch.function_name
  maximum_event_age_in_seconds = 240
  maximum_retry_attempts       = 0
}
resource "aws_iam_role_policy" "portal" {
  name = "case-workflow"
  role = aws_iam_role.lambda["portal"].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.dispatch.arn },
    { Effect = "Allow", Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Scan"], Resource = aws_dynamodb_table.store["cases"].arn },
    { Effect = "Allow", Action = "dynamodb:PutItem", Resource = aws_dynamodb_table.store["decisions"].arn },
  { Effect = "Allow", Action = "dynamodb:GetItem", Resource = aws_dynamodb_table.store["ledger"].arn }] })
}
resource "aws_lambda_function" "portal" {
  function_name    = "${var.prefix}-portal"
  role             = aws_iam_role.lambda["portal"].arn
  filename         = "build/portal.zip"
  source_code_hash = filebase64sha256("build/portal.zip")
  runtime          = "python3.12"
  handler          = "portal.handler"
  architectures    = ["arm64"]
  memory_size      = 512
  timeout          = 15
  tracing_config { mode = "Active" }
  environment { variables = { PREFIX = var.prefix, DISPATCH = aws_lambda_function.dispatch.function_name } }
  depends_on = [aws_iam_role_policy.logging, aws_iam_role_policy.portal]
}
resource "aws_apigatewayv2_api" "portal" {
  name          = "${var.prefix}-portal"
  protocol_type = "HTTP"
}
resource "aws_apigatewayv2_authorizer" "staff" {
  api_id           = aws_apigatewayv2_api.portal.id
  authorizer_type  = "JWT"
  name             = "staff"
  identity_sources = ["$request.header.Authorization"]
  jwt_configuration {
    audience = [aws_cognito_user_pool_client.staff.id]
    issuer   = "https://cognito-idp.${var.region}.amazonaws.com/${aws_cognito_user_pool.staff.id}"
  }
}
resource "aws_apigatewayv2_integration" "portal" {
  api_id                 = aws_apigatewayv2_api.portal.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.portal.invoke_arn
  payload_format_version = "2.0"
}
resource "aws_apigatewayv2_route" "portal" {
  api_id             = aws_apigatewayv2_api.portal.id
  route_key          = "POST /action"
  target             = "integrations/${aws_apigatewayv2_integration.portal.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.staff.id
}
resource "aws_lambda_permission" "api" {
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.portal.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.portal.execution_arn}/*/POST/action"
}
resource "aws_apigatewayv2_stage" "lab" {
  name        = "$default"
  api_id      = aws_apigatewayv2_api.portal.id
  auto_deploy = true
  default_route_settings {
    throttling_burst_limit   = 5
    throttling_rate_limit    = 3
    detailed_metrics_enabled = true
  }
}
output "endpoint" { value = "${aws_apigatewayv2_api.portal.api_endpoint}/action" }
