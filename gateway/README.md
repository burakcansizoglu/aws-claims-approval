# Why the manager does not call the payout tool

A manager signs in to the claims portal and records a decision. A separate IAM role runs the agent. [AgentCore scopes policy history to a session **and** its authenticated principal](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-session-based-temporal.html). Passing the same UUID from a manager's browser cannot add an approval to an agent's history.

The application assigns one opaque UUIDv4 per immutable claim. Its agent signs each `tools/call` via [SigV4 and a policy session header](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/use-gateway-with-policy.html). The MCP target is named `Claims`. Its five tools take a string `claim_id` and an integer `amount_cents`. Use synthetic claim IDs and whole USD cents.

| Call | Where authorization happens | Expected outcome |
|---|---|---|
| `get_claim_schema` and `run_governed_query` | Gateway checks the agent role. The Lambda target uses its own data permissions. | Return only information allowed to the target role. |
| `issue_payout` for $2,500 | The amount passes the gateway. The target checks the stored claim amount, coverage, exceptions and state. | An eligible claim can create one simulated ledger entry. |
| `issue_payout` for $4,200 before approval | The small-amount permit does not apply and no approval response matches. | The gateway denies this call before the handler runs. |
| `request_manager_approval` | Gateway checks the caller. The target acknowledges the handoff. The workflow saves the review state. | The portal displays a pending case. A specialist hold stays separate. |
| `record_approval` | The agent asks the target to read the manager's decision. No caller-supplied approval flag exists. | A matching valid decision returns `{"approved": true}`. This tool cannot create one. |
| `issue_payout` for $4,200 after approval | Dogwood looks back one hour for an approved tool response in this session on this gateway, matching both ID and cents. | The target can write the simulated ledger after rechecking current state. |

## Guardrails and limits

- The gateway limits **access to tools**. Even with an approved event, the target must compare against the **current** trusted amount and decision and block a second ledger write. A prior positive response is still in the history if the manager later revokes it. The one-hour window measures time since the lookup. Enforce expiry of the underlying decision independently.
- The runtime role needs `bedrock-agentcore:InvokeGateway` on this specific gateway. Keep direct access to the target Lambda, manager decision writes and ledger writes off that role. A Lambda target executes with its own identity. Do not rely on the caller's identity being automatically transferred into Lake Formation.
- In the demo the agent stores a summary of the matching citations. The backend checks that evidence record, the manager decision where needed and the governed row. The evidence record depends on trusted agent code. Before extending the design to real claims, make an independent service attest each source and tie its immutable version to the decision. Use a transaction that tests the current decision and inserts the ledger item together if approvals can change.
- The AgentCore policy principal is the [IAM assumed-role ARN without the STS session name](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/example-policies-principal.html). Workload identity restrictions in the calling application or IAM are separate. The [gateway service role permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-permissions.html) include `GetWorkloadAccessToken` for policy history.
- Only a confirmed MCP tool denial triggers the approval branch. A timeout, HTTP 403, malformed MCP result or internal policy failure stops processing. Reconcile the ledger after any uncertain result. On [session invalidation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal.html), create a fresh session and recheck all facts before retrying.
- The example is same-account, same-Region. Terraform manages the IAM execution role, policy engine, enforced gateway, target and two stateless Cedar policies. Provider 6.75.0 supports only `definition.cedar`. The [temporal Dogwood statement](verified-approval.dw.tftpl) uses [Definition.Policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal-authoring.html) in a Terraform-managed [CloudFormation stack](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-bedrockagentcore-policy.html). Use the root project's deployment and destroy commands for the entire stack.

## Verify the policy before relying on it

The offline tests use no credentials. From the repository root with Python and boto3 installed, run

```bash
python -m unittest discover -s gateway -v
python gateway/verify.py
```

For the online checks use an isolated virtual environment with boto3 1.45.8 and the SDK dependencies. Supply the two IDs returned by the module. Both must identify this lab in Ireland. Credentials need `bedrock-agentcore:GetGateway`, `bedrock-agentcore:ListPolicies` and [`greenlight:CheckAction`](https://docs.aws.amazon.com/service-authorization/latest/reference/list_greenlight.html).

```bash
python gateway/verify.py --region eu-west-1 \
  --engine-id "$ENGINE_ID" --gateway-id "$GATEWAY_ID" --execute
```

The helper checks the gateway identity mode and policy attachment, reads this lab's three deployed policies and submits five [AWS Greenlight](https://docs.aws.amazon.com/greenlight/latest/userguide/what-is-greenlight.html) assertions. It loads a single service-model JSON file from the pinned AWS toolkit into a temporary directory. It does not execute the downloaded plugin or apply changes. AWS usage charges may apply.

A `holds` result for `ALWAYS_DENIED` concerns every matching request under this lab's reduced action and event schema. A `holds` result for `SOMETIMES_PERMITTED` means at least one path exists in the model. Check the replay field before treating a witness as replay-confirmed. Neither proves claim eligibility, approval authenticity, idempotency, code behavior or the correctness of data supplied to the model. Run the application tests separately.
