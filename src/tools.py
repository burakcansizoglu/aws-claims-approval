"""Only Gateway may reach the ordinary target. This target never takes arbitrary SQL."""
from common import *
from data_tools import get_claim_schema, run_governed_query, boundary_test

def handler(event, context):
    custom=getattr(context.client_context,"custom",None) or {}
    name=custom.get("bedrockAgentCoreToolName","")
    if not name and event=={"check":"boundaries"}:
        return boundary_test()
    if not name.startswith("Claims___") or set(event)!={"claim_id","amount_cents"}:
        raise ValueError("Unknown request")
    op=name.split('___',1)[1]
    cid=event["claim_id"]
    amount=event["amount_cents"]
    if cid not in AMOUNTS or type(amount)!=int or AMOUNTS[cid]!=amount:
        raise ValueError("Reference or amount mismatch")
    case=read("cases",cid)
    if case.get("state")!="RUNNING" or case.get("amount_cents")!=amount:
        raise ValueError("Case is not open")
    log(cid,op,request=context.aws_request_id,session=case['session'])
    if op=='get_claim_schema':
        return get_claim_schema()
    if op=='run_governed_query':
        return run_governed_query(cid)
    if op=='request_manager_approval':
        return {"requested":True,"queue":"claims-review"}
    verified=bool(matches(read("decisions",cid),case,int(time.time())))
    if op=='record_approval':
        return {"approved":verified}
    if op!='issue_payout':
        raise ValueError("Unknown operation")
    if amount>250000 and not verified:
        raise PermissionError("No matching manager approval")
    # Re-check trusted facts at the write boundary, even after a gateway permit.
    current=run_governed_query(cid)
    proof=read('evidence',cid)
    if (not eligible(current,cid,amount) or proof.get("session")!=case['session']
            or proof.get('policy') is not True or proof.get('inspection') is not True
            or {c['source'] for c in proof['citations']}!={'W-17.pdf',cid+'.pdf'}):
        raise PermissionError("Evidence incomplete or eligibility changed")
    if amount>250000 and not matches(read('decisions',cid),case,int(time.time())):
        raise PermissionError("Approval expired")
    receipt={"claim_id":cid,"amount_cents":amount,"session":case["session"],"revision":case["revision"],
             "receipt":"SIM-"+uuid.uuid4().hex[:10].upper(),"timestamp":int(time.time()),"manager":verified,
             "query_id":current["query_id"]}
    fresh=once("ledger",receipt)
    stored=read("ledger",cid)
    if stored['session']!=case['session'] or stored['amount_cents']!=amount:
        raise RuntimeError("Ledger conflict")
    log(cid,'recorded' if fresh else 'duplicate',receipt=stored['receipt'])
    return {"receipt":stored["receipt"],"created":fresh}
