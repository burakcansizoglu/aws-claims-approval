# Independent, synthetic audit projection of Context search. No catalog-wide federation.
resource "aws_s3tables_table_bucket" "reviewed" {
  name = "${var.prefix}-metadata"
}

resource "aws_s3tables_namespace" "claims" {
  namespace        = "definitions"
  table_bucket_arn = aws_s3tables_table_bucket.reviewed.arn
}

resource "aws_s3tables_table" "metadata" {
  name             = "claims_dictionary"
  namespace        = aws_s3tables_namespace.claims.namespace
  table_bucket_arn = aws_s3tables_table_bucket.reviewed.arn
  format           = "ICEBERG"
  metadata {
    iceberg {
      schema {
        field {
          name = "dataset"
          type = "string"
        }
        field {
          name = "policy_id"
          type = "string"
        }
        field {
          name = "endorsement"
          type = "string"
        }
        field {
          name = "rule_version"
          type = "string"
        }
        field {
          name = "indexed"
          type = "boolean"
        }
      }
    }
  }
}
