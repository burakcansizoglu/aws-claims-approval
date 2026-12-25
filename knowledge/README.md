# Which document belongs to this claim?

A burst pipe can damage the kitchen cabinets even when a policy excludes the cost of the pipe. A manager needs the relevant clause and the inspection from **this** property. A plausible paragraph from another claim is a failure.

## Run the example

Use synthetic files only. The root Terraform stack creates a private input bucket, metadata sidecars, an Amazon S3 Vectors index, an Amazon Bedrock Knowledge Base, its S3 data source and the required IAM grants. The indexer can read this bucket's `evidence/` prefix, invoke Titan Text Embeddings V2 and manage vectors on the dedicated index. The agent can call `Retrieve` on this knowledge base. It gets no S3 object permissions from this module.

1. With ReportLab and boto3 installed, run the following from the repository root **before planning**. Keep the generated PDFs in place until teardown.

```bash
python knowledge/documents.py
python -m unittest discover -s knowledge -p 'test_*.py'
```

2. Follow the root setup instructions to apply the stack. A data source needs a separate sync. Run these checks with your authorized lab profile and `jq` in Bash. If the deployment already synchronized the documents, skip the ingestion command. The direct CLI checks exercise the operator's permissions. Repeat the check through the portal to test the agent role.

```bash
export AWS_DEFAULT_REGION=eu-west-1
kb=$(terraform output -json knowledge)
export KNOWLEDGE_BASE_ID=$(jq -r '.knowledge_base_id' <<< "$kb")
export DOCUMENT_BUCKET=$(jq -r '.bucket_name' <<< "$kb")
export MODEL_ID=$(jq -r '.model_id' <<< "$kb")
source_id=$(jq -r '.data_source_id' <<< "$kb")
python knowledge/ingest.py "$KNOWLEDGE_BASE_ID" "$source_id" --region "$AWS_DEFAULT_REGION"
python knowledge/grounding.py WATER-4200
python knowledge/grounding.py WATER-MISSING
```

3. Inspect the sync status and failed documents under **Amazon Bedrock → Knowledge Bases → your lab → Data source**. A completed sync can precede retrieval visibility. If a citation is missing, verify the five PDFs and five matching metadata files in S3, then repeat the retrieval after a short wait. Check the index dimensions, sidecar key and exact URI before changing permissions. Re-run the sync after replacing a fixture.

| Claim | Expected citations | Independent check |
| --- | --- | --- |
| WATER-1800 | W-17 and kitchen report | Confirm the amount in the authorized register |
| WATER-2500 | W-17 and hallway report | Test the inclusive boundary |
| WATER-4200 | W-17 and living room report | Require a manager for the larger loss |
| WATER-FLAG | W-17 and utility room report | An open flag still blocks the case |
| WATER-MISSING | W-17 only | Hold for an inspection |

## What the evidence check proves

One page per file keeps the snippets easy to verify. Bedrock embeds each file as a single vector with 256 floating-point dimensions. The agent restricts search to two `evidence_id` values and checks the exact S3 URI, metadata and source phrase before including each excerpt. A changed clause triggers a review. The expected phrases in this lab are fixed regression fixtures. They cannot establish legal coverage. A retrieval error must stop this path. No returned text can authorize payment.

The optional Nova Micro summary receives only the two matching excerpts, has no tools and returns at most 80 generated tokens. Model errors leave the original citations available. Treat every summary as untrusted display text even after the sample output checks. Compare it with the PDFs before relying on it. Geographic inference can process these synthetic excerpts in another Region within the profile. For retrieval alone, set `enable_summary = false` on the module and leave `MODEL_ID` empty.

**Scope matters.** Anyone with unrestricted `Retrieve` on this knowledge base could ask for other documents. The metadata filter selects the relevant case inside the application. It does not enforce per-user authorization. Authorize the claim before retrieval. Use a separate trust boundary per audience or a service that enforces document ACLs for real records. Lake Formation permissions on the claims table do not automatically apply to these PDFs.

## Cost and teardown

The initial sync embeds five short PDFs. Each call to `ground` submits one filtered retrieval and, only when both excerpts match and a model is configured, one inference request. Estimate embedding input, vector writes, storage, searches and model input/output separately using [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) and [S3 pricing](https://aws.amazon.com/s3/pricing/). SDK retries can add work.

Wait for the sync to finish before the root cleanup. Terraform sets the data source deletion policy to `DELETE` and removes the dedicated knowledge base, vector index, vector bucket, PDFs, metadata, input bucket and indexer role. Keep the role and vector index available while Bedrock deletes the data source. Do not mix other documents into these buckets.

Read the [S3 connector requirements](https://docs.aws.amazon.com/bedrock/latest/userguide/s3-data-source-connector.html), [S3 Vectors setup](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-setup.html), [knowledge base service role](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-permissions.html), [retrieval filters](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_RetrievalFilter.html) and [geographic inference permissions](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html).
