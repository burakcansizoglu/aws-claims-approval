"""Check the three deployed synthetic claims policies with AWS Greenlight.

The tool schema is intentionally limited to this lab. Use the same Terraform
revision and an isolated policy engine. This script never deploys a policy.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tempfile
import urllib.request
import zipfile

TOOLKIT = "https://downloads.aws.com/aws-greenlight/plugins/LTS/aws-greenlight-toolkit-0.2.1-1.zip"
DIGEST = "a7b273d3daf3f817fafdbac370679e38b9622f0b0dc4a5507900867895521a16"
MODEL = "greenlight/2025-08-27/service-2.json"
SOURCE = ("aws-greenlight-for-agents/plugins/greenlight-for-agents/skills/agent-policies/"
          "scripts/services/models/rpcv2cbor/" + MODEL)
TOOLS = ("get_claim_schema", "run_governed_query", "request_manager_approval",
         "record_approval", "issue_payout")


def schema():
    actions = ['namespace AgentCore {', 'entity IamEntity { id: String };', 'entity Gateway;']
    for tool in TOOLS:
        output = "{ approved: Bool }" if tool == "record_approval" else "{}"
        actions.append(
            f'action "Claims___{tool}" appliesTo {{ principal: IamEntity, resource: Gateway, '
            'context: { input: { claim_id: String, amount_cents: Long }, sessionId: String, '
            'isOutput: Bool, output?: ' + output + ' } };')
    actions.append("}")
    events = []
    for kind in ("request", "response", "error"):
        prefix = "decision " if kind == "request" else ""
        out = "...outputs(A)," if kind == "response" else ""
        events.append(
            f"{prefix}event <A>::{kind} {{ ...inputs(A), {out} "
            "eventPrincipal: principalType(A), eventResource: resourceType(A), "
            "requestId: String, pin sessionId: String = context.sessionId, }")
    return {"actions": "\n".join(actions), "events": "\n".join(events)}


# Keep the assertion independent of the Terraform template. If someone
# deletes the amount correlation the first two protection checks must fail.
NO_RECEIPT = """temporal {
  !(formerly within 1h AgentCore::Action::"Claims___record_approval"::response{
    eventResource: resource, input.claim_id: context.input.claim_id,
    input.amount_cents: context.input.amount_cents, output.approved: true
  })
}"""
CASES = (
    ("above_limit_requires_receipt", "ALWAYS_DENIED", "context.input.amount_cents > 250000 && " + NO_RECEIPT),
    ("sample_4200_no_receipt", "ALWAYS_DENIED", "context.input.amount_cents == 420000 && " + NO_RECEIPT),
    ("invalid_amount", "ALWAYS_DENIED", "context.input.amount_cents <= 0"),
    ("automatic_boundary_possible", "SOMETIMES_PERMITTED", "context.input.amount_cents == 250000 && " + NO_RECEIPT),
    ("sample_4200_possible", "SOMETIMES_PERMITTED", "context.input.amount_cents == 420000"),
)


def read_rules(control, engine):
    result = control.list_policies(policyEngineId=engine)
    items = result["policies"]
    if result.get("nextToken") or len(items) != 3 or {p["name"] for p in items} != {
            "VerifiedApproval", "WithinAutomaticLimit", "ReadAndEscalate"}:
        raise ValueError("Check only this isolated three-policy claims engine")
    rules = []
    for item in sorted(items, key=lambda x: x["name"]):
        if item["status"] != "ACTIVE" or item.get("enforcementMode", "ACTIVE") != "ACTIVE":
            raise ValueError("Wait until all policies are active and enforced")
        definition = item["definition"]
        doc = definition.get("cedar") or definition["policy"]
        rules.append({"id": item["name"], "text": doc["statement"]})
    return rules


def install_model(tmp):
    # Load one reviewed JSON model into a temporary directory. No executable
    # code from the toolkit is imported, installed or invoked.
    with urllib.request.urlopen(TOOLKIT, timeout=45) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise RuntimeError("Review any toolkit update before changing the pinned digest")
    dest = Path(tmp, MODEL)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        dest.write_bytes(archive.read(SOURCE))


def run(args, tmp):
    import botocore.session
    from botocore.config import Config
    session = botocore.session.get_session()
    install_model(tmp)
    session.get_component("data_loader").search_paths.insert(0, tmp)
    control = session.create_client("bedrock-agentcore-control", region_name=args.region)
    policies = read_rules(control, args.engine_id)
    gw = control.get_gateway(gatewayIdentifier=args.gateway_id)
    conf = gw["policyEngineConfiguration"]
    if (conf["mode"] != "ENFORCE" or not conf["arn"].endswith("/" + args.engine_id)
            or gw["authorizerType"] != "AWS_IAM"):
        raise ValueError("Use the deployed IAM gateway bound to the policy engine in ENFORCE")
    scope = 'resource == AgentCore::Gateway::' + json.dumps(gw["gatewayArn"])
    client = session.create_client("greenlight", region_name=args.region,
                                  endpoint_url=f"https://greenlight.{args.region}.api.aws",
                                  config=Config(connect_timeout=5, read_timeout=60,
                                                retries={"total_max_attempts": 1}))
    ok = True
    for name, claim, when in CASES:
        reply = client.check_action(policies=policies, claim=claim, schema=schema(),
                                    action='AgentCore::Action::"Claims___issue_payout"',
                                    environment="AGENT_CORE", when=scope + " && (" + when + ")")
        result = reply["result"]
        outcome = next(iter(result))
        evidence = result[outcome]
        fields = {"test": name, "claim": claim, "result": outcome,
                  "http": reply["ResponseMetadata"]["HTTPStatusCode"]}
        if "example" in evidence:
            fields["replay"] = bool(evidence["example"].get("decidedBy"))
        if "unknown" in result:
            fields["reason"] = result["unknown"].get("reasonCode")
        print(json.dumps(fields), flush=True)
        ok &= outcome == "holds" and fields["http"] == 200
    if not ok:
        raise SystemExit("One or more Greenlight assertions failed or were inconclusive")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--region", default="eu-west-1", choices=["eu-west-1", "us-east-1"])
    p.add_argument("--engine-id")
    p.add_argument("--gateway-id")
    p.add_argument("--execute", action="store_true", help="Send five CheckAction requests to AWS")
    args = p.parse_args()
    if args.execute:
        if not (args.engine_id and args.gateway_id):
            p.error("Supply --engine-id and --gateway-id from the Terraform outputs")
        with tempfile.TemporaryDirectory() as tmp:
            run(args, tmp)
    else:
        print(json.dumps({"schema": schema(), "checks": CASES}, indent=2))
