# A $4,200 water claim needs a manager

A burst pipe damaged a living room. The inspection and the policy agree. Can the agent post $4,200 to the claims ledger? **Only after a manager approves that claim and amount.** Run this lab to see the gateway refuse the first attempt, inspect the evidence, and check the single receipt after approval.

[Read the Nextrazen walkthrough](https://www.nextrazen.com/blog/aws-agentcore-human-approval-insurance-claims) · [Gateway rules](gateway/README.md) · [Data permissions](data/README.md) · [PDF retrieval](knowledge/README.md) · [Cleanup](#clean-up)

> Use a dedicated, empty AWS sandbox in Ireland. All claims, policies and contacts are invented. The ledger simulates a payout. No money moves and no customer receives a notification. AWS resources and model calls can incur charges.

<img src="docs/claims-architecture.png" width="760" alt="The analyst and manager use a local browser. API Gateway authenticates their requests and dispatches a claims agent. AgentCore Gateway evaluates each tool call. The tools Lambda checks the current case before it can insert a DynamoDB receipt.">

## Where the decision happens

| Location | Responsibility |
| --- | --- |
| [Local portal](portal/serve.py) | A loopback Python server uses two Cognito test users. One operator can switch accounts for the demo. Production requires separate people, individual sign-in and MFA. |
| [AWS intake](src/portal.py) | API Gateway checks the Cognito JWT. A Lambda function enforces group and case state, records the human decision and queues an asynchronous [dispatch](src/dispatch.py). DynamoDB holds the review queue. |
| [AgentCore Runtime](src/agent.py) | Python chooses tools. AWS Context finds metadata. Athena returns governed facts. A Bedrock Knowledge Base retrieves the policy and inspection. Nova Micro can summarize excerpts. Its text never grants permission. |
| [Gateway](gateway/main.tf) | IAM authenticates signed MCP calls. Two Cedar rules scope support tools and the $2,500 automatic limit. A [Dogwood rule](gateway/verified-approval.dw.tftpl) requires a recent positive response matching the claim and cents above the limit. |
| [Tools Lambda](src/tools.py) | Reads the retained manager decision, checks current facts and evidence, and conditionally inserts the simulated receipt. The agent role cannot write the ledger. |

The manager's browser never supplies an approval flag to MCP. After approval, the agent calls `record_approval` to **read** the decision under its own policy session. A manager calling a tool with the same UUID would have [a separate session](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-session-based-temporal.html). The stored decision lasts 30 minutes. The gateway looks back one hour. The shorter application deadline still applies.

The agent requests a five-minute [JWT-SVID](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetWebIdentityToken.html) and discards it. Gateway calls use SigV4 with the attested role. The [IAM policy](runtime.tf) checks the workload issuer and SPIFFE subject for protected actions. The tool Lambda has a separate role. Lake Formation limits that role to EU rows and excludes the contact column.

## Build locally

Use Bash on Linux or WSL, a fresh checkout in a private directory, Python 3.11 or 3.12 with venv, jq, AWS CLI v2 and Terraform 1.10 or later. The lab used Python 3.11, AWS CLI 2.43.7 and Terraform 1.16.2 on WSL with the [AWS provider lock](.terraform.lock.hcl) at 6.75.0. The CLI must support `aws glue get-catalog-discovery` and `aws lakeformation list-permissions --include-related TRUE`.

Run one block at a time from the repository root in the same shell. Stop on an error and resolve it before moving on. Keep the checkout and all generated files private. On WSL, use the Linux filesystem for the checkout to preserve permissions.

```bash
umask 077
set -o pipefail
mkdir -p .private build && python3 -m venv .venv
source .venv/bin/activate
(
  set -euo pipefail
  test -n "$VIRTUAL_ENV"
  python -m pip install --upgrade pip
  python -m pip install boto3==1.45.8 botocore==1.45.8 awscrt==0.38.3 pyarrow==27.0.0 'reportlab>=4,<5'
  python data/fixtures.py
  python knowledge/documents.py
  for suite in data knowledge gateway; do
    python -m unittest discover -s "$suite" -v
  done
)
```

Generate the eight-row Parquet file, policy W-17 and four reports once. Check that all three suites pass. Use [ARM64 Linux wheels](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-code-deploy-common-issues.html) for the cloud functions even on an x86 workstation. Keep your local interpreter separate.

```bash
export AGENT_DEPS="$PWD/build/agent-deps"
(
  set -euo pipefail
  python -m pip install --target "$AGENT_DEPS" --only-binary=:all: \
    --platform manylinux_2_28_aarch64 --platform manylinux2014_aarch64 \
    --implementation cp --python-version 3.12 --abi cp312 \
    boto3==1.45.8 botocore==1.45.8 bedrock-agentcore==1.30.0
  python build.py
  terraform init
  terraform validate
)
```

Expect four ZIPs under `build/`. The builder sets [Lambda file permissions](https://docs.aws.amazon.com/lambda/latest/dg/python-package.html) inside the archives without loosening permissions on local files. Keep the ZIPs, PDFs, fixture, Terraform state, plans and `.private/` in place until teardown. Do not commit any of them.

## Deploy in Ireland

Assume a short-lived sandbox role with permission to provision and remove the resources in the Terraform files, including CloudFormation stacks, and to manage the lab's Lake Formation grants. Check these additional permissions before starting.

| Operator task | Required access |
| --- | --- |
| Create the runtime | The CloudFormation caller needs `iam:PassRole` on the execution role and [`iam:PassWorkloadIdentityTemplate`](https://docs.aws.amazon.com/IAM/latest/UserGuide/workload-identity-agentcore.html) on the lab template with `iam:PassedToService` set to `bedrock-agentcore.amazonaws.com`. This workload identity feature is in preview. |
| Index the evidence | Read and change Glue catalog discovery, manage and search the disposable AWS Context graph and connection, read the Nova inference profile and start and inspect Bedrock ingestion jobs. |
| Check the metadata | Use `context:SearchAgentContext` and the [S3 Tables actions](https://docs.aws.amazon.com/service-authorization/latest/reference/list_s3tables.html) for the disposable table. Under `s3tables:`, grant `GetTable`, `GetChannel`, `GetTableData`, `PutTableData`, `GetTableMetadataLocation` and `UpdateTableMetadataLocation`. |
| Exercise the app | Use `cognito-idp:DescribeUserPool`, `cognito-idp:AdminSetUserPassword` and `cognito-idp:AdminInitiateAuth` on the disposable pool. Keep these admin permissions off normal user accounts. |
| Verify results | Use `lambda:InvokeFunction` on the tools function for the boundary probe, `greenlight:CheckAction` and the [policy read permissions](gateway/README.md). Read the ledger, worker logs, CloudTrail event history and X-Ray service graph. |

These are operator permissions for this exercise. Keep the agent limited to its execution role. The Nova profile can route synthetic excerpts to another EU Region. Budget for retrieval, inference, AgentCore, Athena, storage, requests and logging. Stop the lab after testing.

### 1. Confirm the sandbox

The following path assumes **no Glue databases** and **discovery initially off**. [Catalog discovery](https://docs.aws.amazon.com/glue/latest/dg/catalog-auto-discovery.html) affects the entire account in this Region. Have the account owner authorize the temporary change first. Use a different sandbox if either precondition fails. Keep the same AWS profile for the CLI, SDK and Terraform.

```bash
export AWS_REGION=eu-west-1 AWS_DEFAULT_REGION=eu-west-1 AWS_PAGER="" AWS_DEFAULT_OUTPUT=json
(
  set -euo pipefail
  set -C
  aws sts get-caller-identity
  aws glue get-databases --output json | jq -e '.DatabaseList | length == 0'
  aws glue get-catalog-discovery --output json > .private/discovery-before.json
  jq -e '.Mode == "OPTED_OUT"' .private/discovery-before.json
)
```

### 2. Create the stack

Generate the prefix **once** for a fresh checkout. Inspect the plan before applying. It should create only this lab. Do not target individual components.

```bash
(
  set -euo pipefail
  set -C
  jq -e '.Mode == "OPTED_OUT"' .private/discovery-before.json
  prefix="nxwater$(python -c 'import secrets; print(secrets.token_hex(4))')"
  printf 'prefix = "%s"\n' "$prefix" > lab.auto.tfvars
  terraform plan -out=.private/base.tfplan
)
```

Check the account and prefix. Apply only the reviewed plan. If an apply fails, inspect the existing state and create a fresh plan with the same prefix before retrying.

```bash
(
  set -euo pipefail
  terraform apply .private/base.tfplan
  terraform output -json context_config > .private/context-config.json
  terraform output -json knowledge > .private/kb.json
  terraform output -json gateway > .private/gateway.json
)
```

Terraform manages three CloudFormation stacks for the workload issuer and template, the runtime's identity binding and the temporal policy. These expose fields missing in the pinned native provider. The [data module](data/main.tf) uses narrowly scoped hooks to clear default grants on the **new** database and manage the filtered SELECT grant. Leave Python and the AWS CLI available during destroy.

### 3. Index the two evidence sources

Check that only the expected database exists. This block enables discovery only after verifying the account, Region, database and starting mode. Run it once with the approved sandbox identity.

```bash
python - <<'PY'
import json
from pathlib import Path
import boto3
cfg = json.loads(Path(".private/context-config.json").read_text())
g = boto3.client("glue")
names = [db["Name"] for page in g.get_paginator("get_databases").paginate()
         for db in page["DatabaseList"]]
if (cfg["account"] != boto3.client("sts").get_caller_identity()["Account"]
        or cfg["region"] != g.meta.region_name or names != [cfg["database"]]
        or g.get_catalog_discovery()["Mode"] != "OPTED_OUT"
        or json.loads(Path(".private/discovery-before.json").read_text())["Mode"] != "OPTED_OUT"):
    raise SystemExit("Unexpected sandbox. Stop.")
g.put_catalog_discovery(Mode="OPTED_IN")
print(g.get_catalog_discovery()["Mode"])
PY
```

When the mode is `OPTED_IN`, create a connection and graph with the SDK. Then sync the five PDFs once. A failed sync or a timeout calls for inspection of the original job before retrying.

```bash
(
  set -euo pipefail
  python data/context_setup.py setup
  python knowledge/ingest.py "$(jq -r .knowledge_base_id .private/kb.json)" \
    "$(jq -r .data_source_id .private/kb.json)" --region "$AWS_REGION"
  terraform plan -var-file=.private/claims-context.tfvars.json -out=.private/bind.tfplan
)
```

Inspect the binding changes before applying.

```bash
terraform apply .private/bind.tfplan && python data/context_setup.py status
```

The second apply binds the tools role to the new graph and exposes its ID to the Lambda function. Keep supplying the same var file for later plans. Wait for search to find `water_claims`, `W-17` and `E07` before using the portal. Repeat only the status command while the index catches up.

Publish one reviewed metadata row to S3 Tables. This is a separate application-written Iceberg record. The original cases remain in Parquet. Wait for a committed snapshot with one row before cleanup. If the write times out, check status first.

```bash
python data/iceberg.py append && python data/iceberg.py status
```

## Verify the controls

The [Greenlight checker](gateway/verify.py) downloads a checksum-pinned AWS JSON model, reads the deployed statements and checks five properties over a reduced schema. Require five `holds` results. A policy proof cannot verify who wrote a decision, how a real handler behaves or whether an insurance contract covers a loss.

```bash
(
  set -euo pipefail
  python gateway/verify.py --execute --region "$AWS_REGION" \
    --gateway-id "$(jq -r .gateway_id .private/gateway.json)" \
    --engine-id "$(jq -r .policy_engine_id .private/gateway.json)"
  prefix=$(terraform output -raw prefix)
  aws lambda invoke --function-name "$prefix-tools" --output json \
    --cli-binary-format raw-in-base64-out --payload '{"check":"boundaries"}' \
    .private/boundaries.json | jq -e '.StatusCode == 200 and .FunctionError == null'
  jq -e '.eu_rows == 7 and .us_rows == 0 and .contact_denied and .source_denied' \
    .private/boundaries.json
)
```

### Run the five cases

Use the [API verifier](verify.py) for three cases and the browser for the two remaining cases. Both clients use Cognito admin authentication and rotate random passwords for the test users. Keep the local proxy on loopback. Anyone with local access can exercise both roles.

```bash
python verify.py && jq -e '.api_verified == true' .private/checks.json && python portal/serve.py
```

The script opens WATER-2500, WATER-FLAG and WATER-MISSING. It expects HTTP 401 without a JWT, 403 for role violations, 400 for an amount override and 409 for a replay. If an earlier run failed, inspect the case and ledger before considering `python verify.py --retry-errors`.

Open [Claims desk](http://127.0.0.1:8391/). As **Analyst**, select WATER-1800 and WATER-4200 in turn and choose **Start triage**. Watch **Decision history**. The first HTTP response acknowledges submission. Wait for the worker to return a final state.

| Claim | Expected result |
| --- | --- |
| WATER-1800 | Posted automatically when the evidence matches. |
| WATER-2500 | Posted at the exact inclusive threshold. |
| WATER-4200 | Review after Gateway blocks the first payout attempt. No receipt yet. |
| WATER-FLAG | On hold even though the amount is below the limit. |
| WATER-MISSING | On hold because the inspection is absent. |

For WATER-4200, compare both cited excerpts with the PDFs in `knowledge/output/pdf/`. Switch to **Manager** and choose **Approve $4,200**. Wait for **Posted** and a single receipt. **Reject** is an alternative terminal branch for a fresh run. The decision can only be recorded once.

**Optional feedback exercise.** Before closing the portal, use **Suggest clarifying the pipe repair exclusion** as Manager on the posted WATER-4200 case. After stopping the portal, follow [the separate review procedure](data/README.md#keep-feedback-separate-from-payout-approval). It stages a fixed, reviewable clarification in AWS Context. Publishing it does not change policy limits or train the model.

Use Ctrl+C to stop the portal, then inspect the receipt and worker log. The ledger should contain exactly three entries if you approved the large claim and ran all cases successfully. A retry requires reconciling the previous attempt. Avoid resubmitting a timed-out decision.

```bash
prefix=$(terraform output -raw prefix)
aws dynamodb scan --table-name "$prefix-ledger" --consistent-read \
  --query 'Items[].[claim_id.S,amount_cents.N,receipt.S]' --output table
aws logs tail "/aws/lambda/$prefix-dispatch" --since 30m --format short
python verify.py --audit-only
```

The audit check looks back 90 minutes. It counts matching STS token events among the latest 50 returned and reports X-Ray function counts. Event delivery can lag. Use CloudWatch logs for case events, X-Ray for sampled segments and CloudTrail for available AWS API events. The stack does not enable a dedicated CloudTrail data-event trail. A portal history is an application record. Do not claim a complete distributed trace from that record alone.

For console checks in Ireland, open AgentCore Gateway and inspect the deployed policy engine, then open DynamoDB and compare the lab ledger with the CLI output. The optional [observer role](observer.tf) is disabled by default. It requires a deployment session from an assumed IAM role and grants read access to lab details and selected regional listings.

## Clean up

Stop the portal, wait for the worker and ingestion to finish, and confirm the same AWS account and Region. Use the original private directory, Terraform state and virtual environment. If setup failed partway through, check each stage that ran. A successful Terraform destroy alone cannot remove SDK-created resources or undo the discovery setting.

```bash
(
  set -euo pipefail
  aws sts get-caller-identity
  if test -f .private/claims-curation.json; then
    closed=$(jq -r '.closed // false' .private/claims-curation.json)
    if test "$closed" != true; then python data/curation.py cleanup; fi
  fi
  if test -f .private/claims-context.json; then python data/context_setup.py cleanup; fi
)
```

Stop if either cleanup command failed. Verify that the lab graph and connection are absent. Restore discovery in the original sandbox only. Skip the restore block if discovery was never enabled. If any other actor changed the catalog during the test, coordinate with the account owner before changing discovery.

```bash
python - <<'PY'
import json
from pathlib import Path
import boto3
cfg = json.loads(Path(".private/context-config.json").read_text())
g = boto3.client("glue")
names = [db["Name"] for page in g.get_paginator("get_databases").paginate()
         for db in page["DatabaseList"]]
if (cfg["account"] != boto3.client("sts").get_caller_identity()["Account"]
        or cfg["region"] != g.meta.region_name or names != [cfg["database"]]
        or json.loads(Path(".private/discovery-before.json").read_text())["Mode"] != "OPTED_OUT"):
    raise SystemExit("Unexpected account, Region, database list or baseline. Stop.")
if g.get_catalog_discovery()["Mode"] == "OPTED_IN":
    g.put_catalog_discovery(Mode="OPTED_OUT")
if g.get_catalog_discovery()["Mode"] != "OPTED_OUT":
    raise SystemExit("Check discovery status before continuing.")
print("OPTED_OUT")
PY
```

Check for `OPTED_OUT` with no errors. Review the destroy plan before applying it. Include the same optional inputs you used during provisioning.

```bash
(
  set -euo pipefail
  aws glue get-catalog-discovery --output json | jq -e '.Mode == "OPTED_OUT"'
  vars=()
  if test -f .private/claims-context.tfvars.json; then
    vars+=(-var-file=.private/claims-context.tfvars.json)
  fi
  terraform plan -destroy "${vars[@]}" -out=.private/remove.tfplan
)
```

After review, apply the destroy plan. The runtime can take several minutes to disappear. If a partial apply left no Terraform outputs, the original prefix is in `lab.auto.tfvars`.

```bash
(
  set -euo pipefail
  prefix=$(awk -F'"' '/^prefix = / {print $2}' lab.auto.tfvars)
  [[ "$prefix" =~ ^nxwater[a-z0-9]{6,12}$ ]]
  terraform apply .private/remove.tfplan
  terraform state list
  aws glue get-catalog-discovery
  aws logs describe-log-groups --log-group-name-prefix "/aws/bedrock-agentcore/runtimes/$prefix" \
    --query 'logGroups[].logGroupName'
)
```

Confirm the state is empty. Check the prefix in CloudFormation, IAM, Bedrock, AgentCore, S3, S3 Tables, S3 Vectors, Athena, Glue, DynamoDB, Cognito, Lambda, API Gateway and CloudWatch. Review service-created runtime log groups independently. Delete only the exact disposable group you have identified. Retain private recovery information until cleanup succeeds. AWS audit and billing history can remain.

## Production boundary

The synthetic fixtures use fixed coverage facts and matching excerpts. The application trusts the agent's evidence record. A real claims platform needs independent evidence validation, per-user document access, separate approvers, immutable decision versions and transactional checks against a current authorization. A conditional ledger insert protects against a duplicate item. It does not make an external bank transfer idempotent.

[MIT license](LICENSE)
