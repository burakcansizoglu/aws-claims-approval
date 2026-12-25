resource "aws_cloudwatch_log_group" "logs" {
  for_each          = aws_iam_role.lambda
  name              = "/aws/lambda/${var.prefix}-${each.key}"
  retention_in_days = 1
}
resource "aws_iam_role_policy" "logging" {
  for_each = aws_iam_role.lambda
  name     = "trace"
  role     = each.value.name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.logs[each.key].arn}:*" },
  { Effect = "Allow", Action = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"], Resource = "*" }] })
}
resource "aws_iam_role_policy" "tools" {
  name = "ledger"
  role = aws_iam_role.lambda["tools"].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "dynamodb:GetItem", Resource = [for t in aws_dynamodb_table.store : t.arn] },
  { Effect = "Allow", Action = "dynamodb:PutItem", Resource = aws_dynamodb_table.store["ledger"].arn }] })
}
resource "aws_lambda_function" "tools" {
  function_name    = "${var.prefix}-tools"
  role             = aws_iam_role.lambda["tools"].arn
  filename         = "build/tools.zip"
  source_code_hash = filebase64sha256("build/tools.zip")
  runtime          = "python3.12"
  handler          = "tools.handler"
  architectures    = ["arm64"]
  memory_size      = 768
  timeout          = 65
  tracing_config { mode = "Active" }
  environment { variables = merge({ PREFIX = var.prefix }, module.data.tool_env) }
  depends_on = [aws_iam_role_policy.logging, aws_iam_role_policy.tools]
}
module "gateway" {
  source          = "./gateway"
  region          = var.region
  prefix          = var.prefix
  agent_role_arn  = aws_iam_role.agent.arn
  tool_lambda_arn = aws_lambda_function.tools.arn
}
output "gateway" { value = module.gateway }
