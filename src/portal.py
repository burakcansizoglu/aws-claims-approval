"""Only reachable through API Gateway's Cognito JWT authorizer."""
from common import *
import re

def response(code,**body):
    return dict(statusCode=code,headers={"content-type":"application/json","cache-control":"no-store"},
                body=json.dumps(body,default=int))

def listing():
    rows={r['claim_id']:r for r in table("cases").scan(ConsistentRead=True)["Items"]}
    return response(200,cases=[{k:v for k,v in rows.get(cid,dict(claim_id=cid,amount_cents=a,state="NEW")).items()
        if k not in ("session","analyst","attempt")} for cid,a in AMOUNTS.items()])

def handler(event,context):
    claims=event["requestContext"]["authorizer"]["jwt"]["claims"]
    groups=re.findall("[a-z]+",str(claims.get('cognito:groups','')))
    if claims.get('token_use')!='id' or groups not in (['analyst'],['manager']):
        return response(403,error="A single staff group is required.")
    role=groups[0]
    sub=claims['sub']
    body=json.loads(event['body'])
    action=body.get("action")
    if set(body)-{"action","claim_id"}:
        return response(400,error="Only the claim reference and action are accepted.")
    if action=='list':
        return listing()
    cid=body.get('claim_id')
    if cid not in AMOUNTS:
        return response(400,error="Unknown case.")
    if action not in ({"analyst":{"open","retry"},"manager":{"approve","reject","suggest"}}[role]):
        log(cid,"forbidden",role=role,actor=sub,action=action)
        return response(403,error="Wrong role for this action.")
    case=read("cases",cid)
    previous_attempt=case.get("attempt")
    state=case.get("state","NEW")
    log(cid,action,actor=sub,role=role,request=event['requestContext']['requestId'])
    conflict=response(409,error="Decision already recorded or state changed.")
    if action=='open' and state=="NEW":
        case=dict(claim_id=cid,amount_cents=AMOUNTS[cid],state='NEW',analyst=sub,session=str(uuid.uuid4()),
                  revision="W17-E07-v1",events=["Analyst submitted the claim"])
    elif action in ('approve','reject') and state=='REVIEW' and sub!=case['analyst']:
        decision={k:case[k] for k in ('claim_id','amount_cents','session','revision')}
        decision.update(verdict=action,manager=sub,expires=int(time.time())+1800)
        if not once("decisions",decision):
            return conflict
        case["events"].append("Manager approved this amount" if action=="approve" else "Manager rejected the request")
        case["manager"]=True
        if action=='reject':
            case.update(state="REJECTED",reason="Manager declined the simulated payout.")
    elif action=='suggest' and state=='POSTED' and case.get('manager') and not case.get('feedback'):
        case["feedback"]=True
        case['events'].append("Policy clarification proposed for review")
    elif action=='retry' and state=='ERROR':
        if read("ledger",cid):
            return response(409,error="Receipt exists. Reconcile before retrying.")
        case["events"].append("Analyst requested another check")
    else:
        return conflict
    if action not in ('reject','suggest'):
        case.update(state="RUNNING",reason="Checking the claim…",attempt=str(uuid.uuid4()))
    try:
        if state=='NEW':
            if not once('cases',case):
                return conflict
        else:
            table("cases").put_item(Item=case,ConditionExpression="#s=:old AND attempt=:prev",
                ExpressionAttributeNames={"#s":"state"},ExpressionAttributeValues={":old":state,":prev":previous_attempt})
    except ClientError as exc:
        if exc.response['Error']['Code']=='ConditionalCheckFailedException':
            return conflict
        raise
    if case['state']=='RUNNING':
        boto3.client('lambda').invoke(FunctionName=os.environ['DISPATCH'],InvocationType='Event',
            Payload=json.dumps(dict(claim_id=cid,attempt=case["attempt"])).encode())
    return listing()
