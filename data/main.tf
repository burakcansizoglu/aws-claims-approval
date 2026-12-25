variable "prefix" { type = string }
variable "region" { type = string }
variable "tool_role_name" { type = string }
variable "tool_role_arn" { type = string }
variable "context_arn" {
  type    = string
  default = ""
}

data "aws_caller_identity" "here" {}
locals {
  account = data.aws_caller_identity.here.account_id
  catalog = "arn:aws:glue:${var.region}:${local.account}:catalog"
  columns = [
    { name = "claim_id", type = "string", comment = "Unique synthetic claim reference" },
    { name = "amount_cents", type = "bigint", comment = "Proposed indemnity in US cents" },
    { name = "fraud", type = "boolean", comment = "Referral flag, not a finding of fraud" },
    { name = "inspection", type = "boolean", comment = "Inspection report on file" },
    { name = "covered", type = "boolean", comment = "Coverage supplied by the core policy system" },
    { name = "policy_id", type = "string", comment = "W-17 water damage policy" },
    { name = "endorsement", type = "string", comment = "E07 is the active burst pipe endorsement" },
    { name = "region", type = "string", comment = "Servicing region" },
    { name = "cause", type = "string", comment = "Loss cause for historical comparison" },
    { name = "closed", type = "boolean", comment = "True for historical records" },
    { name = "contact", type = "string", comment = "Restricted synthetic field" }
  ]
  fixture = "${path.root}/.private/water.parquet"
}

resource "aws_s3_bucket" "source" {
  bucket = "${var.prefix}-water-fixture"
}

resource "aws_s3_bucket_public_access_block" "source" {
  bucket                  = aws_s3_bucket.source.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_object" "fixture" {
  bucket                 = aws_s3_bucket.source.id
  key                    = "claims/water.parquet"
  source                 = local.fixture
  source_hash            = filesha256(local.fixture)
  server_side_encryption = "AES256"
  depends_on             = [aws_s3_bucket_public_access_block.source]
}

resource "aws_glue_catalog_database" "claims" {
  name        = var.prefix
  description = "Synthetic water damage claims with historical comparators"
}

# v6.75.0 cannot send [] to Glue using create_table_default_permission.
# Only this isolated DB changes. Never edit regional DataLakeSettings.
resource "terraform_data" "table_defaults" {
  triggers_replace = [aws_glue_catalog_database.claims.id]
  lifecycle {
    replace_triggered_by = [aws_glue_catalog_database.claims]
  }
  provisioner "local-exec" {
    environment = {
      REGION  = var.region
      ACCOUNT = local.account
      DB      = aws_glue_catalog_database.claims.name
      INPUT = jsonencode({
        Name                          = aws_glue_catalog_database.claims.name, Description = aws_glue_catalog_database.claims.description,
        CreateTableDefaultPermissions = []
      })
    }
    command = <<-SHELL
      set -eu
      test "$(aws sts get-caller-identity --query Account --output text --region "$REGION")" = "$ACCOUNT"
      aws glue update-database --region "$REGION" --catalog-id "$ACCOUNT" --name "$DB" --database-input "$INPUT"
      test "$(aws glue get-database --region "$REGION" --catalog-id "$ACCOUNT" --name "$DB" --query 'Database.CreateTableDefaultPermissions' --output json)" = "[]"
    SHELL
  }
}

resource "aws_glue_catalog_table" "claims" {
  name          = "water_claims"
  database_name = aws_glue_catalog_database.claims.name
  table_type    = "EXTERNAL_TABLE"
  description   = "Water damage claims under policy W-17. E07 covers burst pipe damage. Compare closed cases by cause and endorsement. Refer exceptions to staff."
  parameters    = { classification = "parquet", EXTERNAL = "TRUE" }
  storage_descriptor {
    location      = "s3://${aws_s3_bucket.source.id}/claims/"
    input_format  = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"
    ser_de_info {
      serialization_library = "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
    }
    dynamic "columns" {
      for_each = local.columns
      content {
        name    = columns.value.name
        type    = columns.value.type
        comment = columns.value.comment
      }
    }
  }
  depends_on = [terraform_data.table_defaults, aws_s3_object.fixture]
}

resource "aws_iam_role" "location" {
  name = "${var.prefix}-lake"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "lakeformation.amazonaws.com" }
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "location" {
  name = "fixture-only"
  role = aws_iam_role.location.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:ListBucket", "s3:GetBucketLocation"], Resource = aws_s3_bucket.source.arn },
      { Effect = "Allow", Action = "s3:GetObject", Resource = "${aws_s3_bucket.source.arn}/claims/*" }
    ]
  })
}

# Register after creating the table. The tool gets no direct S3 permissions.
resource "aws_lakeformation_resource" "source" {
  arn                     = "${aws_s3_bucket.source.arn}/claims"
  role_arn                = aws_iam_role.location.arn
  use_service_linked_role = false
  depends_on              = [aws_iam_role_policy.location, aws_glue_catalog_table.claims]
}

resource "aws_lakeformation_data_cells_filter" "eu" {
  table_data {
    table_catalog_id = local.account
    database_name    = aws_glue_catalog_database.claims.name
    table_name       = aws_glue_catalog_table.claims.name
    name             = "eu_claims"
    column_names     = [for c in local.columns : c.name if c.name != "contact"]
    row_filter {
      filter_expression = "region = 'EU'"
    }
  }
  depends_on = [aws_lakeformation_resource.source]
}

# v6.75.0 reads a principal + DataCellsFilter pair, which a table creator
# can be denied despite a successful GrantPermissions. Read via the table.
resource "terraform_data" "select" {
  triggers_replace = {
    account   = local.account
    principal = var.tool_role_arn
    region    = var.region
    database  = aws_glue_catalog_database.claims.name
    table     = aws_glue_catalog_table.claims.name
    filter    = aws_lakeformation_data_cells_filter.eu.table_data[0].name
  }
  lifecycle {
    replace_triggered_by = [aws_lakeformation_data_cells_filter.eu]
  }
  provisioner "local-exec" {
    working_dir = path.module
    command     = "python3 filter_grant.py grant '${jsonencode(self.triggers_replace)}'"
  }
  provisioner "local-exec" {
    when        = destroy
    working_dir = path.module
    command     = "python3 filter_grant.py revoke '${jsonencode(self.triggers_replace)}'"
  }
}

resource "aws_athena_workgroup" "tool" {
  name          = "${var.prefix}-tool"
  force_destroy = true
  configuration {
    bytes_scanned_cutoff_per_query     = 10485760
    enforce_workgroup_configuration    = true
    publish_cloudwatch_metrics_enabled = true
    managed_query_results_configuration {
      enabled = true
    }
    engine_version {
      selected_engine_version = "Athena engine version 3"
    }
  }
}

resource "aws_iam_role_policy" "tool" {
  role = var.tool_role_name
  name = "${var.prefix}-claims-query"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Effect = "Allow", Action = ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults", "athena:StopQueryExecution", "athena:GetWorkGroup"], Resource = aws_athena_workgroup.tool.arn },
      { Effect = "Allow", Action = ["glue:GetTable", "glue:GetDatabase", "glue:GetPartitions"], Resource = [local.catalog, aws_glue_catalog_database.claims.arn, aws_glue_catalog_table.claims.arn] },
      { Effect = "Allow", Action = "lakeformation:GetDataAccess", Resource = "*" }
      ], var.context_arn == "" ? [] : [
      { Effect = "Allow", Action = ["context:SearchAgentContext"], Resource = var.context_arn }
    ])
  })
}

resource "aws_iam_role" "metadata" {
  name = "${var.prefix}-ingest"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "glue.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account }
        ArnLike      = { "aws:SourceArn" = [local.catalog, "${local.catalog}/*"] }
      }
    }]
  })
}

resource "aws_iam_role_policy" "metadata" {
  name = "catalog"
  role = aws_iam_role.metadata.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow", Action = "context:IngestAgentContext", Resource = "*"
        Condition = {
          StringEquals = { "aws:ResourceAccount" = local.account }
          ArnLike      = { "context:SourceArn" = [local.catalog, "${local.catalog}/*"] }
        }
      },
      { Effect = "Allow", Action = "glue:SendMetadata", Resource = local.catalog }
    ]
  })
}

output "tool_env" {
  value = {
    CLAIM_DB         = aws_glue_catalog_database.claims.name
    CLAIM_WORKGROUP  = aws_athena_workgroup.tool.name
    CLAIM_CONTEXT_ID = var.context_arn == "" ? "" : reverse(split("/", var.context_arn))[0]
    CLAIM_REGION     = var.region
    CLAIM_SOURCE     = aws_s3_bucket.source.id
  }
}

output "context_config" {
  value = {
    database  = aws_glue_catalog_database.claims.name
    region    = var.region
    catalog   = local.catalog
    role      = aws_iam_role.metadata.arn
    account   = local.account
    workgroup = aws_athena_workgroup.tool.name
    source    = aws_s3_bucket.source.id
  }
}
