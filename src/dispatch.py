from common import *
from botocore.config import Config

def handler(event,context):
    cid=event["claim_id"]
    case=read("cases",cid)
    if case.get('state')!='RUNNING' or case.get("attempt")!=event.get("attempt"):
        return
    log(cid,'dispatch',session=case['session'],request=context.aws_request_id)
    try:
        runtime=boto3.client("bedrock-agentcore",config=Config(read_timeout=135,retries={"total_max_attempts":1}))
        response=runtime.invoke_agent_runtime(
            agentRuntimeArn=os.environ["AGENT_ARN"],runtimeSessionId=case['session'],
            contentType="application/json",accept="application/json",
            payload=json.dumps(dict(claim_id=cid,session=case['session'],resume=case.get("manager",False))).encode())
        answer=json.loads(response["response"].read())
        if answer.get("state") not in {"REVIEW","HOLD","POSTED","ERROR"}:
            raise ValueError("Unknown response")
        log(cid,"runtime",state=answer['state'],error=answer.pop('diagnostic',''),events=answer['events'],
            request=response['ResponseMetadata']['RequestId'])
    except Exception as e:
        log(cid,"failed",code=type(e).__name__,reason=str(e)[:320])
        answer={"state":"ERROR","reason":"Runtime failed. Inspect the trace before retrying.","events":["Agent call incomplete"]}
    receipt=read("ledger",cid)
    if receipt and receipt['session']==case['session'] and receipt['amount_cents']==case['amount_cents']:
        answer.update(state="POSTED",receipt=receipt['receipt'],reason="Simulated only. No money moved.")
    elif answer['state']=='POSTED':
        answer.update(state="ERROR",reason="No ledger receipt found.")
    case["events"]+=answer.pop("events",[])
    for key in ("state","receipt","reason","citations","summary","model_status","similar_claims"):
        if key in answer: case[key]=answer[key]
    table("cases").put_item(Item=case,ConditionExpression="#s=:running AND attempt=:id",
        ExpressionAttributeNames={"#s":"state"},ExpressionAttributeValues={":running":"RUNNING",":id":event["attempt"]})
