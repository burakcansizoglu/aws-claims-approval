"""Bounded workflow on AgentCore. Nova writes a sentence. Code chooses the actions."""
from bedrock_agentcore import BedrockAgentCoreApp
from common import *
from grounding import ground
from gateway_client import call, PermissionDenied, GatewayError

app = BedrockAgentCoreApp()

@app.entrypoint
def run(payload, context):
    cid=payload["claim_id"]
    amount=AMOUNTS[cid]
    sid=payload["session"]
    if str(uuid.UUID(sid,version=4)) != sid:
        raise ValueError("Invalid policy session")
    events=[]
    def invoke(tool):
        log(cid,"request",tool=tool,session=sid)
        result=call(os.environ['GATEWAY_URL'],os.environ['LAB_REGION'],sid,tool,cid,amount)
        log(cid,"returned",tool=tool,session=sid)
        return result
    def outcome(state,reason,**details):
        return dict(state=state,reason=reason,events=events,**details)
    try:
        # Never log or return the JWT. AWS calls use SigV4 with the attested role.
        sts=boto3.client("sts",region_name=os.environ['LAB_REGION'])
        svid=sts.get_web_identity_token(TokenType="JWT_SVID", Audience=["https://claims.example.invalid"],
            SigningAlgorithm="RS256",DurationSeconds=300)
        if not svid.get('WebIdentityToken'):
            raise RuntimeError("STS token unavailable")
        del svid
        events.append("STS issued a short-lived JWT-SVID")
        schema=invoke("get_claim_schema")
        if not schema["context"].get("table_found"):
            return outcome("ERROR","AWS Context has not indexed the claims table yet.")
        events.append("AWS Context found the claims dataset")
        facts=invoke("run_governed_query")
        if facts["claim_id"]!=cid or facts["amount_cents"]!=amount:
            return outcome("HOLD","Claim or amount changed.")
        events.append("Athena returned the authorized row")
        proof=ground(cid)
        if proof['policy'] and proof['inspection']:
            events.append("Policy and inspection retrieved")
        info={k:proof[k] for k in ('summary','citations','model_status')}
        info["similar_claims"]=facts["similar_claims"]
        if not eligible(facts,cid,amount) or not proof['policy'] or not proof['inspection']:
            reason="Fraud referral requires separate investigation." if facts["fraud"] else "Inspection or policy evidence incomplete."
            invoke('request_manager_approval')
            events.append("Specialist hold · no release permitted")
            return outcome("HOLD",reason,**info)
        once("evidence",dict(claim_id=cid,session=sid,policy=True,inspection=True,citations=proof["citations"]))
        if payload["resume"]:
            if invoke("record_approval").get("approved") is not True:
                return outcome("HOLD","Manager decision missing or expired.",**info)
            events.append("Manager decision verified for this amount")
        try:
            entry=invoke("issue_payout")
        except PermissionDenied:
            if amount<=250000 or payload['resume']:
                return outcome("ERROR","Unexpected policy refusal. Check the policy session.",**info)
            events.append("Gateway denied issue_payout")
            if invoke("request_manager_approval").get("requested") is not True:
                raise RuntimeError("Queue failed")
            events.append("Sent to the claims manager")
            return outcome("REVIEW","The amount exceeds the $2,500 automatic limit.",**info)
        events.append("Gateway permitted issue_payout")
        events.append("One simulated ledger entry")
        return outcome("POSTED","Simulated only. No money moved.",receipt=entry['receipt'],**info)
    except Exception as exc:
        code=exc.response["Error"]["Code"] if isinstance(exc,ClientError) else type(exc).__name__
        detail=str(exc)[:100] if isinstance(exc,GatewayError) else ""
        log(cid,'failed',code=code,detail=detail)
        return outcome("ERROR","Stopped before confirmation. Check the audit trail.",diagnostic=code+" "+detail)

if __name__=="__main__":
    app.run()
