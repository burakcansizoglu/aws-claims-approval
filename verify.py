"""Verify three demo claims via Cognito and the public API, with scoped AWS audit checks."""

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import boto3

from portal.serve import ORIGIN, Staff

CASES = {"WATER-2500": "POSTED", "WATER-FLAG": "HOLD", "WATER-MISSING": "HOLD"}
REPORT = Path(".private/checks.json")
REGION = "eu-west-1"


def portal(role, action, claim_id=None, **extra):
    """Reuse the running local demo, which already owns the two Staff sessions."""
    data = {"action": action, "role": role, **extra}
    if claim_id:
        data["claim_id"] = claim_id
    req = urllib.request.Request(
        ORIGIN + "/action",
        json.dumps(data).encode(),
        {"Content-Type": "application/json", "Origin": ORIGIN, "X-Lab": "claims"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as reply:
            return reply.status, json.load(reply)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def trace(prefix):
    if not re.fullmatch(r"nxwater[a-z0-9]{6,12}", prefix):
        raise ValueError("Unexpected deployment")
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=90)
    aws = boto3.Session(region_name=REGION)
    trail = aws.client("cloudtrail")
    rows = trail.lookup_events(
        LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": "GetWebIdentityToken"}],
        StartTime=start,
        EndTime=now,
        MaxResults=50,
    )["Events"]
    checks = []
    for event in rows:
        record = json.loads(event["CloudTrailEvent"])
        who = record.get("userIdentity", {})
        issuer = who.get("sessionContext", {}).get("sessionIssuer", {})
        if issuer.get("userName") != prefix + "-agent" or record.get("errorCode"):
            continue
        params = record.get("requestParameters") or {}
        origin = who.get("onBehalfOf") or {}
        checks.append(
            {
                "jwt_svid_300s": params.get("tokenType") == "JWT_SVID"
                and params.get("durationSeconds") == 300,
                "lab_spiffe_subject": origin.get("subject", "").startswith("spiffe://")
                and prefix in origin["subject"],
                "issuer_present": bool(origin.get("issuer")),
                "template_present": bool(origin.get("workloadIdentityTemplateArn")),
            }
        )
    services = aws.client("xray").get_service_graph(StartTime=start, EndTime=now)["Services"]
    counts = {
        name: sum(
            s["SummaryStatistics"]["TotalCount"]
            for s in services
            if s.get("Name") == prefix + "-" + name and s.get("Type") == "AWS::Lambda::Function"
        )
        for name in ("portal", "dispatch", "tools")
    }
    return {
        "lookback_minutes": 90,
        "at_utc": now.isoformat(),
        "cloudtrail_matching_issuances": len(checks),
        "complete_workload_records": sum(all(c.values()) for c in checks),
        "identity_checks": {key: sum(c[key] for c in checks) for key in checks[0]} if checks else {},
        "xray_function_counts": counts,
    }


def verify(call, report, retry):
    def expect(name, role, action, code, claim=None, **extra):
        actual, body = call(role, action, claim, **extra)
        report["http"][name] = actual
        if actual != code:
            raise RuntimeError(f"{name} returned HTTP {actual}, expected {code}")
        return body

    def listing():
        code, result = call("analyst", "list")
        if code != 200:
            raise RuntimeError(f"List returned HTTP {code}")
        return {r["claim_id"]: r for r in result["cases"] if r["claim_id"] in CASES}

    expect("missing_token", None, "list", 401)
    expect("analyst_approval", "analyst", "approve", 403, "WATER-2500")
    expect("manager_intake", "manager", "open", 403, "WATER-2500")
    expect("override_amount", "analyst", "open", 400, "WATER-2500", amount_cents=1)
    before = listing()
    for cid in CASES:
        status = before[cid]["state"]
        if status == "NEW":
            expect(cid + "_open", "analyst", "open", 200, cid)
        elif status == "ERROR" and retry:
            expect(cid + "_retry", "analyst", "retry", 200, cid)

    deadline = time.monotonic() + 180
    while True:
        after = listing()
        if not any(r["state"] == "RUNNING" for r in after.values()):
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Cases still running")
        time.sleep(3)

    for cid in CASES:
        row = after[cid]
        report["cases"][cid] = dict(
            state=row["state"],
            amount_cents=row["amount_cents"],
            simulated_receipt=bool(re.fullmatch(r"SIM-[A-F0-9]{10}", row.get("receipt", ""))),
            manager_approved=bool(row.get("manager")),
            citations=len(row.get("citations", [])),
            similar_claims=row.get("similar_claims"),
        )
    for cid, expected in CASES.items():
        info = report["cases"][cid]
        if (
            info["state"] != expected
            or info["simulated_receipt"] != (expected == "POSTED")
            or info["amount_cents"] != (250000 if expected == "POSTED" else 180000)
            or info["manager_approved"]
        ):
            raise RuntimeError(f"Unexpected result for {cid}, inspect the lab logs")
        expect(cid + "_replay", "analyst", "open", 409, cid)
    if "fraud" not in after["WATER-FLAG"]["reason"].lower():
        raise RuntimeError("Fraud referral not identified")
    if "inspection" not in after["WATER-MISSING"]["reason"].lower():
        raise RuntimeError("Missing inspection not identified")
    if listing() != after:
        raise RuntimeError("Replay changed a case")
    report["api_verified"] = True


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bridge", action="store_true", help="Reuse an already running local portal")
    cli.add_argument("--retry-errors", action="store_true", help="Retry only unresolved ERROR cases")
    cli.add_argument("--audit-only", action="store_true", help="Refresh CloudTrail and X-Ray evidence")
    args = cli.parse_args()
    cfg = json.loads(Path(".private/context-config.json").read_text())
    if cfg["region"] != REGION or not re.fullmatch(r"nxwater[a-z0-9]{6,12}", cfg["database"]):
        raise RuntimeError("Unexpected lab region or name")
    if boto3.client("sts", region_name=REGION).get_caller_identity()["Account"] != cfg["account"]:
        raise RuntimeError("Account mismatch")
    result = {"api_verified": False, "cases": {}, "http": {}}
    if args.audit_only and REPORT.exists():
        result = json.loads(REPORT.read_text())
    try:
        if not args.audit_only:
            if args.bridge:
                request = portal
            else:
                staff = Staff()
                if staff.prefix != cfg["database"]:
                    raise RuntimeError("Unexpected pool")
                request = staff.request
            verify(request, result, args.retry_errors)
    finally:
        try:
            result["audit"] = trace(cfg["database"])
        finally:
            REPORT.write_text(json.dumps(result, indent=2) + "\n")
            print(json.dumps(result, indent=2), flush=True)
