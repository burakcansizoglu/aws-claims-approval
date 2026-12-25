"""Bounds one AWS Context connection to the synthetic database. No account setting changes."""
import argparse
import json
import re
from pathlib import Path
import time

import boto3
from botocore.exceptions import ClientError

BASE = Path(__file__).resolve().parents[1] / ".private"
STATE = BASE / "claims-context.json"
VARS = BASE / "claims-context.tfvars.json"


def store(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2))
    tmp.replace(path)


def main(action):
    config = json.loads((BASE / "context-config.json").read_text())
    name = config["database"]
    if not re.fullmatch("nxwater[a-z0-9]{6,12}", name):
        raise SystemExit("Unexpected database name")
    session = boto3.Session(region_name=config["region"])
    account = session.client("sts").get_caller_identity()["Account"]
    if account != config["account"] or config["catalog"] != f'arn:aws:glue:{config["region"]}:{account}:catalog':
        raise SystemExit("Unexpected account or region")
    ctx, glue = session.client("context"), session.client("glue")
    state = json.loads(STATE.read_text()) if STATE.exists() else {"catalog": config["catalog"], "name": name}
    if state["catalog"] != config["catalog"] or state["name"] != name:
        raise SystemExit("Unexpected state")
    if action == "setup":
        if state.get("closed"):
            raise SystemExit("Previous lab closed. Start with a new lab directory.")
        if glue.get_catalog_discovery()["Mode"] != "OPTED_IN":
            raise SystemExit("Missing approved catalog discovery setting")
        if [x["Name"] for x in glue.get_databases()["DatabaseList"]] != [name]:
            raise SystemExit("Expected an isolated sandbox")
        glue.get_table(DatabaseName=name, Name="water_claims")
        db_path = [{"level": "glueDatabase", "id": name}]
        tags = {"Project": name, "Environment": "synthetic", "Lifecycle": "ephemeral", "Owner": "claims-lab"}
        if not state.get("conn"):
            conn = ctx.create_connection(
                name=name, clientToken=name+"-catalog",
                dataSource={"type": "GLUE_DATA_CATALOG", "location":{"arn":config["catalog"]}},
                ingestionConfig={"roleArn": config["role"]}, tags=tags,
                scope={"selectors":[{"path":[{"level":"glueService", "id":"GLUE"}] + db_path}]})
            state["conn"] = conn["id"]
            store(STATE, state)
        print("Connection",ctx.get_connection(connectionId=state["conn"])["status"])
        if not state.get("graph"):
            obj = ctx.create_agent_context(
                name=name, clientToken=name+"-graph", tags=tags,
                description="W-17 water damage policy. E07 refers to burst pipe cover. Historical claims are context only. A manager decision never changes the policy.",
                connectionMappings=[{"connectionId":state["conn"],
                    "ontologyMappings":[{"ontologyId":ctx.get_ontology(ontologyId="data")["arn"]}],
                    "pathSegments":db_path}])
            state.update(graph=obj["id"], arn=obj["arn"])
            store(STATE, state)
        store(VARS, {"context_arn": state["arn"]})
    if action == "cleanup":
        for key, get, drop, param in [
            ("graph",ctx.get_agent_context,ctx.delete_agent_context,"agentContextId"),
            ("conn",ctx.get_connection,ctx.delete_connection,"connectionId")
        ]:
            if key not in state:
                continue
            args = {param:state[key]}
            for i in range(90):
                try:
                    obj = get(**args)
                except ClientError as exc:
                    if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                        raise
                    print(key,"removed")
                    break
                if obj["name"] != name:
                    raise SystemExit("Name mismatch, stopping cleanup")
                if i == 0 and obj["status"] != "DELETING":
                    drop(**args, **({"deletionMode":"RETAIN"} if key=="conn" else {}))
                time.sleep(4)
            else:
                raise TimeoutError("Retry cleanup")
        if any(obj["name"]==name for obj in ctx.list_connections()["items"]+ctx.list_agent_contexts()["items"]):
            raise SystemExit("Lab resources still listed. Retry cleanup.")
        state["closed"] = True
        store(STATE, state)
        print("Lab graph and connection absent. Restore the original discovery mode separately.")
        return
    obj = ctx.get_agent_context(agentContextId=state["graph"])
    print("Agent Context", obj["status"])
    if obj["status"] == "ACTIVE":
        hits = ctx.search_agent_context(agentContextId=state["graph"],query="water_claims",searchType="AUTO")["items"]
        print("Hits",len(hits), "water_claims found", "water_claims" in str(hits).lower())
        print("W-17 indexed", "W-17" in str(hits), "E07 indexed", "E07" in str(hits))
        store(BASE / "context-hits.json", json.loads(json.dumps(hits,default=str)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup","status","cleanup"])
    main(parser.parse_args().action)
