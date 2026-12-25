"""Append one metadata row, with no case data. Never claim an automatic AWS export."""
import argparse
import json
import re
from urllib.parse import urlparse
import boto3
from botocore.config import Config
from context_setup import BASE, STATE
TABLE_NAME = "water_claims"

def main(action):
    config = json.loads((BASE / "context-config.json").read_text())
    name = config["database"]
    if not re.fullmatch("nxwater[a-z0-9]{6,12}", name):
        raise SystemExit("Unexpected database name")
    session = boto3.Session(region_name=config["region"])
    account = session.client("sts").get_caller_identity()["Account"]
    if account != config["account"]:
        raise SystemExit("Account mismatch")
    bucket = f'arn:aws:s3tables:{config["region"]}:{account}:bucket/{name}-metadata'
    tables = session.client("s3tables",config=Config(retries={"total_max_attempts":1}))
    table = tables.get_table(tableBucketARN=bucket,namespace="definitions",name="claims_dictionary")
    arn = table["tableARN"]
    if table["format"] != "ICEBERG" or not arn.startswith(bucket+"/table/"):
        raise SystemExit("Unexpected table")
    receipt = BASE / "metadata-request.json"
    if action == "append":
        if receipt.exists():
            raise SystemExit("Possible duplicate. Inspect status instead.")
        graph = json.loads(STATE.read_text())
        if graph["name"] != name or graph.get("closed"):
            raise SystemExit("Unexpected graph")
        ctx = session.client("context")
        hits = ctx.search_agent_context(agentContextId=graph["graph"],query=TABLE_NAME,searchType="AUTO")["items"]
        if not all(word in str(hits).lower() for word in (TABLE_NAME,"e07","w-17")):
            raise SystemExit("Wait for searchable metadata with both policy identifiers.")
        row = dict(dataset=TABLE_NAME,policy_id="W-17",endorsement="E07",rule_version="v1",indexed=True)
        with receipt.open("x") as f:
            json.dump({"table":arn, "row":row},f)
        response = tables.put_rows(tableARN=arn,payload=(json.dumps(row)+"\n").encode(),
                                  payloadFormat="JSON",checksumAlgorithm="CRC32")
        print("PutRows", response["ResponseMetadata"]["HTTPStatusCode"],"accepted",row)
        return
    channel = tables.get_channel(tableARN=arn)
    print("Default channel",channel["state"],"pending",channel.get("approximateNumberOfBufferedRows"),channel.get("errorCode"))
    metadata = urlparse(table["metadataLocation"])
    location = urlparse(table["warehouseLocation"])
    if metadata.scheme != "s3" or metadata.netloc != location.netloc or not metadata.path.startswith(location.path.rstrip("/")+"/"):
        raise SystemExit("Check returned warehouse and metadata locations")
    body = session.client("s3").get_object(Bucket=metadata.netloc,Key=metadata.path.lstrip("/"))["Body"].read()
    manifest = json.loads(body)
    current = next((s for s in manifest.get("snapshots",[]) if s["snapshot-id"] == manifest.get("current-snapshot-id")), None)
    if not current:
        raise SystemExit("No committed snapshot yet. Wait and run status again.")
    count = current["summary"].get("total-records")
    print("Iceberg format version",manifest["format-version"],"latest snapshot rows",count)
    if str(count) != "1":
        raise RuntimeError("Check snapshot summary")

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["append","status"])
    main(parser.parse_args().action)
