terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.75.0, < 7"
    }
  }
}

variable "prefix" { type = string }
variable "region" { type = string }
variable "agent_role_name" { type = string }
variable "enable_summary" {
  type        = bool
  default     = true
  description = "Allow the agent to call the Amazon Nova Micro geographic inference profile for an optional synthetic summary."
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
locals {
  account   = data.aws_caller_identity.current.account_id
  bedrock   = "arn:${data.aws_partition.current.partition}:bedrock:${var.region}"
  embedding = "${local.bedrock}::foundation-model/amazon.titan-embed-text-v2:0"
  model_id  = startswith(var.region, "eu-") ? "eu.amazon.nova-micro-v1:0" : "us.amazon.nova-micro-v1:0"
  tags      = { Project = var.prefix, Component = "claim-evidence" }
  documents = toset(["W-17", "WATER-1800", "WATER-2500", "WATER-4200", "WATER-FLAG"])
}

data "aws_bedrock_inference_profile" "summary" {
  count                = var.enable_summary ? 1 : 0
  inference_profile_id = local.model_id
}

# One isolated input bucket. Terraform owns every PDF and metadata sidecar.
resource "aws_s3_bucket" "documents" {
  bucket = "${var.prefix}-evidence"
  tags   = local.tags
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_object" "document" {
  for_each     = local.documents
  bucket       = aws_s3_bucket.documents.id
  key          = "evidence/${each.key}.pdf"
  source       = "${path.module}/output/pdf/${each.key}.pdf"
  source_hash  = filesha256("${path.module}/output/pdf/${each.key}.pdf")
  content_type = "application/pdf"
  tags         = local.tags
  depends_on   = [aws_s3_bucket_public_access_block.documents]
}

resource "aws_s3_object" "metadata" {
  for_each     = local.documents
  bucket       = aws_s3_bucket.documents.id
  key          = "${aws_s3_object.document[each.key].key}.metadata.json"
  content_type = "application/json"
  content      = jsonencode({ metadataAttributes = { evidence_id = each.key } })
  tags         = local.tags
}

resource "aws_s3vectors_vector_bucket" "claims" {
  vector_bucket_name = "${var.prefix}-vectors"
  tags               = local.tags
}

resource "aws_s3vectors_index" "claims" {
  vector_bucket_name = aws_s3vectors_vector_bucket.claims.vector_bucket_name
  index_name         = "evidence"
  data_type          = "float32"
  dimension          = 256
  distance_metric    = "cosine"
  metadata_configuration {
    non_filterable_metadata_keys = ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
  }
  tags = local.tags
}

resource "aws_iam_role" "indexer" {
  name = "${var.prefix}-kb"
  tags = local.tags
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "bedrock.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account }
        ArnLike      = { "aws:SourceArn" = "${local.bedrock}:${local.account}:knowledge-base/*" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "indexer" {
  name = "index-synthetic-evidence"
  role = aws_iam_role.indexer.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "bedrock:InvokeModel", Resource = local.embedding },
      {
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.documents.arn
        Condition = { StringEquals = { "aws:ResourceAccount" = local.account } }
      },
      {
        Effect    = "Allow"
        Action    = "s3:GetObject"
        Resource  = "${aws_s3_bucket.documents.arn}/evidence/*"
        Condition = { StringEquals = { "aws:ResourceAccount" = local.account } }
      },
      {
        Effect = "Allow"
        Action = [
          "s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:DeleteVectors",
          "s3vectors:QueryVectors", "s3vectors:GetIndex"
        ]
        Resource = aws_s3vectors_index.claims.index_arn
      }
    ]
  })
}

resource "aws_bedrockagent_knowledge_base" "claims" {
  name       = "${var.prefix}-claims"
  role_arn   = aws_iam_role.indexer.arn
  tags       = local.tags
  depends_on = [aws_iam_role_policy.indexer]

  knowledge_base_configuration {
    type = "VECTOR"
    vector_knowledge_base_configuration {
      embedding_model_arn = local.embedding
      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions          = aws_s3vectors_index.claims.dimension
          embedding_data_type = "FLOAT32"
        }
      }
    }
  }

  storage_configuration {
    type = "S3_VECTORS"
    s3_vectors_configuration {
      index_arn = aws_s3vectors_index.claims.index_arn
    }
  }
}

resource "aws_bedrockagent_data_source" "claims" {
  name                 = "claim-evidence"
  knowledge_base_id    = aws_bedrockagent_knowledge_base.claims.id
  data_deletion_policy = "DELETE"
  depends_on           = [aws_s3_object.metadata]
  data_source_configuration {
    type = "S3"
    s3_configuration {
      bucket_arn         = aws_s3_bucket.documents.arn
      inclusion_prefixes = ["evidence/"]
    }
  }
  vector_ingestion_configuration {
    chunking_configuration {
      # One-page files. A separate evidence_id filter and URI check bind each result.
      chunking_strategy = "NONE"
    }
  }
}

resource "aws_iam_role_policy" "agent" {
  name = "${var.prefix}-read-documents"
  role = var.agent_role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      { Effect = "Allow", Action = "bedrock:Retrieve", Resource = aws_bedrockagent_knowledge_base.claims.arn }
      ], [for profile in data.aws_bedrock_inference_profile.summary : {
        Effect = "Allow", Action = "bedrock:InvokeModel", Resource = profile.inference_profile_arn
        }], [for profile in data.aws_bedrock_inference_profile.summary : {
        Effect    = "Allow"
        Action    = "bedrock:InvokeModel"
        Resource  = [for model in profile.models : model.model_arn]
        Condition = { StringEquals = { "bedrock:InferenceProfileArn" = profile.inference_profile_arn } }
    }])
  })
}

output "knowledge_base_id" { value = aws_bedrockagent_knowledge_base.claims.id }
output "data_source_id" { value = aws_bedrockagent_data_source.claims.data_source_id }
output "bucket_name" { value = aws_s3_bucket.documents.id }
output "model_id" { value = var.enable_summary ? local.model_id : "" }
output "vector_bucket_name" { value = aws_s3vectors_vector_bucket.claims.vector_bucket_name }
