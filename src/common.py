import os, json, time, uuid
import boto3
from decimal import Decimal
from botocore.exceptions import ClientError

AMOUNTS = {"WATER-4200":420000,"WATER-1800":180000,"WATER-2500":250000,
           "WATER-FLAG":180000,"WATER-MISSING":180000}

def table(kind):
    return boto3.resource("dynamodb").Table(os.environ["PREFIX"]+"-"+kind)

def read(kind, cid):
    row=table(kind).get_item(Key={"claim_id":cid},ConsistentRead=True).get("Item",{})
    return json.loads(json.dumps(row,default=int))

def once(kind, obj):
    try:
        table(kind).put_item(Item=obj,ConditionExpression="attribute_not_exists(claim_id)")
        return True
    except ClientError as exc:
        if exc.response['Error']['Code']!='ConditionalCheckFailedException':
            raise
        return False

def log(cid, event, **fields):
    print(json.dumps({"claim":cid,"event":event,"at":int(time.time()),**fields},default=str),flush=True)

def eligible(facts,cid,amount):
    return (facts.get('claim_id')==cid and facts.get('amount_cents')==amount and
            facts.get('fraud') is False and facts.get('covered') is True and
            facts.get('inspection') is True and facts.get('region')=='EU' and
            facts.get('policy_id')=='W-17' and facts.get('endorsement')=='E07')

def matches(decision, case, now):
    return (decision.get('verdict')=='approve' and decision.get('expires',0)>now
            and decision.get('manager') and decision['manager']!=case['analyst']
            and all(decision.get(k)==case[k] for k in ('claim_id','amount_cents','session','revision')))
