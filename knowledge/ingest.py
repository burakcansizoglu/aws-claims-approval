"""Start one sync of the Terraform-created KB and require a clean ingestion."""
import argparse
import json
import time

import boto3
from botocore.config import Config


def ingest(kb, source, region):
    client = boto3.client("bedrock-agent", region_name=region,
                          config=Config(read_timeout=10, connect_timeout=3,
                                        retries={"total_max_attempts": 2}))
    params = {"knowledgeBaseId": kb, "dataSourceId": source}
    record = client.get_data_source(**params)["dataSource"]
    if record["name"] != "claim-evidence":
        raise RuntimeError("Unexpected data source. Check the stack outputs.")
    job = client.start_ingestion_job(**params)["ingestionJob"]
    params["ingestionJobId"] = job["ingestionJobId"]
    deadline = time.monotonic() + 480
    last = None
    while time.monotonic() < deadline:
        job = client.get_ingestion_job(**params)["ingestionJob"]
        status = job["status"]
        stats = job.get("statistics", {})
        if status != last:
            print(json.dumps({"status": status, "statistics": stats}), flush=True)
            last = status
        if status in {"FAILED", "STOPPED"} or stats.get("numberOfDocumentsFailed"):
            raise RuntimeError(job.get("failureReasons") or "Ingestion failed")
        if status == "COMPLETE":
            if stats.get("numberOfDocumentsScanned", 0) < 5:
                raise RuntimeError("Check that all five PDFs were scanned.")
            return
        time.sleep(5)
    raise TimeoutError("Check the existing ingestion job before retrying or destroying.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kb")
    cli.add_argument("source")
    cli.add_argument("--region", default="eu-west-1")
    args = cli.parse_args()
    ingest(args.kb, args.source, args.region)
