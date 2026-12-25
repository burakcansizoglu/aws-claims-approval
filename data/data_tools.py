"""Only fixed claim lookups. The Lambda role cannot read the underlying S3 object."""
import os
import re
import time
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

TABLE = "water_claims"
COLUMNS = ["claim_id","amount_cents","fraud","inspection","covered","policy_id","endorsement","region","cause","closed"]


@lru_cache(maxsize=4)
def _client(service):
    return boto3.client(service, region_name=os.environ["CLAIM_REGION"],
                        config=Config(connect_timeout=2, read_timeout=5,
                                      retries={"total_max_attempts":2, "mode":"standard"}))


def get_claim_schema():
    table = _client("glue").get_table(DatabaseName=os.environ["CLAIM_DB"], Name=TABLE)["Table"]
    columns = [c["Name"] for c in table["StorageDescriptor"]["Columns"]]
    if set(columns) != set(COLUMNS):
        raise RuntimeError("Unexpected Glue visibility. Check the Lake Formation grant.")
    graph = os.getenv("CLAIM_CONTEXT_ID")
    context = {"status":"disabled", "hits":0, "table_found":False, "endorsement_found":False}
    if graph:
        hits = _client("context").search_agent_context(
            agentContextId=graph, query=TABLE, searchType="AUTO", maxResults=25)["items"]
        # Never pass free-form catalog text or protected column names into the agent.
        text = str(hits).lower()
        found = TABLE in text
        context = {"status":"found" if found else "pending", "hits":len(hits), "table_found":found,
                   "endorsement_found":found and "e07" in text and "w-17" in text}
    return {"table":TABLE, "columns":columns, "context":context}


class QueryFailed(RuntimeError):
    pass


def _query(sql):
    athena = _client("athena")
    started = athena.start_query_execution(
        QueryString=sql, QueryExecutionContext={"Database":os.environ["CLAIM_DB"]},
        WorkGroup=os.environ["CLAIM_WORKGROUP"])
    qid = started["QueryExecutionId"]
    deadline = time.monotonic() + 16
    while time.monotonic() < deadline:
        status = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        if status["State"] == "SUCCEEDED":
            break
        if status["State"] in ("CANCELLED","FAILED"):
            raise QueryFailed(status.get("StateChangeReason","Athena query failed"))
        time.sleep(0.25)
    else:
        athena.stop_query_execution(QueryExecutionId=qid)
        raise TimeoutError("Athena deadline")
    result = athena.get_query_results(QueryExecutionId=qid, MaxResults=10)
    if result.get("NextToken"):
        raise RuntimeError("Unexpected result size")
    return qid, [[c.get("VarCharValue") for c in r["Data"]] for r in result["ResultSet"]["Rows"][1:]]


def _truth(value):
    if value not in ("true", "false"):
        raise ValueError("Missing or invalid flag")
    return value == "true"


def run_governed_query(claim_id):
    if not isinstance(claim_id, str) or not re.fullmatch(r"WATER-[A-Z0-9]{1,14}", claim_id):
        raise ValueError("Invalid claim ID")
    # Only the constrained reference changes. No caller-supplied SQL. Region is enforced by LF.
    sql = f"""
        WITH history AS (
          SELECT cause, endorsement, region, count(*) AS similar
          FROM water_claims WHERE closed = true GROUP BY cause, endorsement, region
        )
        SELECT c.claim_id, c.amount_cents, c.fraud, c.inspection, c.covered, c.policy_id,
               c.endorsement, c.region, coalesce(h.similar,0)
        FROM water_claims c
        LEFT JOIN history h ON c.cause = h.cause AND c.endorsement = h.endorsement AND c.region = h.region
        WHERE c.claim_id = '{claim_id}' AND c.closed = false LIMIT 2
    """
    qid, rows = _query(sql)
    if not rows:
        raise LookupError("Claim unavailable")
    if len(rows) != 1 or len(rows[0]) != 9:
        raise RuntimeError("Untrusted claim cardinality")
    ident, amount, fraud, inspection, covered, policy, endorsement, region, similar = rows[0]
    if ident != claim_id or region != "EU" or not policy or not endorsement or int(amount) <= 0:
        raise RuntimeError("Untrusted result")
    return {"claim_id":ident, "amount_cents":int(amount), "fraud":_truth(fraud),
            "inspection":_truth(inspection), "covered":_truth(covered), "policy_id":policy,
            "endorsement":endorsement, "region":region, "similar_claims":int(similar), "query_id":qid}


def boundary_test():
    """Private provisioning check. Do not register as an MCP tool."""
    _, rows = _query("SELECT count_if(region = 'EU'), count_if(region <> 'EU') FROM water_claims")
    if rows != [["7","0"]]:
        raise RuntimeError("Row boundary failed")
    try:
        _query("SELECT contact FROM water_claims LIMIT 1")
    except QueryFailed as err:
        if not re.search(r"column_not_found|cannot be resolved|not authorized|access.denied|insufficient.*permission",
                         str(err), re.IGNORECASE):
            raise
    else:
        raise RuntimeError("Column boundary failed")
    try:
        _client("s3").head_object(Bucket=os.environ["CLAIM_SOURCE"], Key="claims/water.parquet")
    except ClientError as err:
        if err.response["ResponseMetadata"]["HTTPStatusCode"] != 403:
            raise
    else:
        raise RuntimeError("Source access unexpectedly allowed")
    return {"eu_rows":7,"us_rows":0,"contact_denied":True,"source_denied":True}
