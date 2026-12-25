# How the claims tools read data

The analyst can select a case. Neither the analyst nor the model supplies SQL, an S3 URI or a Lake Formation principal.

| Component | Where it runs | Responsibility |
| --- | --- | --- |
| [Fixture generator](fixtures.py) | Operator workstation | Build one eight-row Parquet file with synthetic contact fields. Terraform uploads it to a private S3 prefix. |
| [Glue and Lake Formation](main.tf) | AWS in the lab Region | Catalog the file, register its prefix, grant the tools role filtered SELECT and expose its allowed columns through Glue. |
| [AWS Context](context_setup.py) | Regional graph with an isolated Glue connection | Find the table and terms W-17 and E07 in indexed metadata. Search does not attest that an individual has insurance. |
| [Schema and SQL tools](data_tools.py) | Lambda behind AgentCore Gateway | Return an allowlisted schema and search flags, issue a fixed Athena query and check the returned record. |
| Athena | Dedicated engine v3 workgroup | Read the registered table through Lake Formation. Keep query results in Athena managed storage. |
| [Metadata projection](iceberg.py) | Operator to Amazon S3 Tables | Publish one reviewed metadata row after a graph search, with no case data. |

## Read the evidence

The eight records consist of five current EU cases, two closed EU comparisons and one out-of-region case. The tools role has a ten-column allowlist. Lake Formation hides the synthetic contact column entirely. Exclusion is different from generating a masked value.

The role cannot directly fetch the source file. [Lake Formation vends access to Athena](https://docs.aws.amazon.com/athena/latest/ug/lf-athena-access.html) for the registered prefix. A new column stays hidden until added to the filter. The role and workgroup are dedicated to this synthetic EU population. All EU cases share this role, so this is regional filtering, not separate authorization for each adjuster. Keep access to [workgroup results and history](https://docs.aws.amazon.com/athena/latest/ug/lf-athena-user-permissions.html) narrow.

Invoke `{"check":"boundaries"}` directly on the tools Lambda as the lab operator. This check is intentionally absent from MCP. It runs these probes under the same execution role as the normal tools.

| Test | Expected outcome |
| --- | --- |
| Count EU and other rows without a WHERE clause | 7 EU, 0 outside EU |
| Select the restricted contact field | Query denied or column unavailable |
| Head the source object using the Lambda role | HTTP 403 |
| Look up WATER-4200 | 420000 US cents, two closed comparisons, W-17, E07 |

The [Lake Formation filter](https://docs.aws.amazon.com/lake-formation/latest/dg/data-filtering.html) restricts reads. Dates, loss cause and policy decisions in a production insurer need authoritative versioned records. Here the coverage flag and active endorsement are fixtures. The historical count joins only by loss cause, region and endorsement. It has no role in the payout threshold.

## Provision

Use an empty sandbox, the project’s pinned provider, AWS CLI v2, Python, boto3 with Context and S3 Tables support, and PyArrow. Use one identity and Region for Terraform and the CLI. Keep the local state, credentials and receipts private.

1. From the project root run `python data/fixtures.py` before the first plan. Follow the root instructions for the initial Terraform apply. The data module creates no account-wide Lake Formation settings. Its CLI hook sets an empty default permission list **only for the new database** before creating its table. Terraform's AWS 6.75.0 provider skips an empty create-table default list.
2. The table creator has [implicit grant rights](https://docs.aws.amazon.com/lake-formation/latest/dg/implicit-permissions.html). The scoped [grant helper](filter_grant.py) checks for exactly SELECT on the EU filter and verifies it via [ListPermissions](https://docs.aws.amazon.com/cli/latest/reference/lakeformation/list-permissions.html) on the table with related grants included. A request using both principal and filter can fail at readback even after a successful grant. There is no need to make the caller a regional Lake Formation administrator.
3. Save `terraform output -json context_config > .private/context-config.json`. Enable catalog discovery only with the account owner’s approval, after capturing the original mode. The helper requires an isolated account and does not change discovery. The AWS 6.75.0 Terraform provider does not expose AWS Context resources.
4. Run `python data/context_setup.py setup`, then `python data/context_setup.py status` to check availability. Use `-var-file=.private/claims-context.tfvars.json` for the next Terraform plan so the tools role gets search permission only on this graph. An active graph can still have zero indexed matches. Check search separately before testing the end-to-end path.
5. The Context graph describes [AWS native structured sources](https://docs.aws.amazon.com/context/latest/userguide/aws-native-structured-sources.html). Metadata can be discoverable even when the corresponding rows are denied. Keep sensitive names out of metadata and expose only a small allowlist from the schema tool.
6. When the search returns the policy identifiers, run `python data/iceberg.py append` once. The publisher checks the synthetic dataset and terms, then writes an explicit review record into a [separate Iceberg table](iceberg.tf). This is an application projection, separate from the claims source. It does not configure regional federation or assert that a managed export occurred. [PutRows](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-tables-putrows-how-it-works.html) accepts a write before the snapshot is visible. Run `python data/iceberg.py status` to inspect the channel and snapshot. An ambiguous timeout needs investigation before any replay because the API can append duplicates.

## Keep feedback separate from payout approval

The manager can flag a useful clarification after WATER-4200 posts. A separate operator proposes a fixed sentence from the synthetic policy. The script checks the case, decision and simulated receipt against each other. The claim reference, amount, session and revision must match. A previous payment or an arbitrary note cannot become an access rule.

Run the following from the project root using the disposable graph and original private state. A new [curation policy](hold_direct.cedar) holds all direct edits on that graph while allowing normal ingestion to proceed. It does not configure Gateway. Review the [instructions](https://docs.aws.amazon.com/context/latest/userguide/retrieval-instructions.html) against the W-17 PDF and its exclusion before passing the exact revision printed by `review`.

```bash
python data/curation.py prepare
python data/curation.py iam
# After manager approval, successful simulated posting and a manager suggestion
python data/curation.py propose
python data/curation.py review
python data/curation.py publish --revision "$REVIEWED_REVISION"
python data/curation.py status
```

The proposer checks for an empty instruction set first. A held change should show `PENDING_REVIEW`. The reviewer verifies the only operation against the fixed clarification. Publication is explicit and bound to the reviewed revision. Check the change set for `PUBLISHED`, then wait for search to read the exact text. In a real deployment give independent reviewers a separate role. The `iam` command renders two scoped [IAM examples](https://servicereference.us-east-1.amazonaws.com/v1/context/context.json) in the private directory without assigning either. The operator performing setup and teardown needs separate administration rights. Never give either write permission to the tool Lambda.

Retrieval instructions affect future AWS Context agentic retrieval. They do not change regular metadata search, Athena, Lake Formation, model weights, Gateway rules or simulated receipts. A publication check alone cannot show whether future answers improved.

## Costs and teardown

The tool workgroup limits scanned data per query to 10 MiB. The limit does not cap the number of calls, so also bound retries. Check [Athena pricing](https://aws.amazon.com/athena/pricing/), [AWS Context pricing](https://aws.amazon.com/data/context/pricing/) and [S3 charges](https://aws.amazon.com/s3/pricing/) for your Region. Athena [managed results](https://docs.aws.amazon.com/athena/latest/ug/managed-results.html) expire automatically. They remain sensitive while available.

Stop callers and run `python data/curation.py cleanup` first if you prepared a policy. It rejects a still-pending lab proposal and removes the temporary review policy. Then run `python data/context_setup.py cleanup` to remove the disposable graph, including any published instruction, and verify the graph and connection are absent. Restore the original discovery mode with the account owner. Keep the scripts and original state in place while Terraform destroys the stack so the destroy hook can revoke the exact grant first. The disposable S3 Tables register is managed by Terraform. Verify the table bucket, registered prefix, Glue database, Athena workgroup, fixture bucket and temporary roles are gone.

## Offline tests

Run `cd data && python -m unittest -v test_data test_curation` from the project root. SQLite tests cover claim cardinality, cents, missing flags and result scope. Curation tests cover approval matching, stale revisions, changed operations and SDK request structures. Cloud data permissions require the live probes described above.
