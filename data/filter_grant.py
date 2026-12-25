"""Manage only one grant. Read a table with IncludeRelated, not a filter/principal pair."""
import json
import re
import subprocess
import sys
import time


def run(action, config):
    account, db, principal = config["account"], config["database"], config["principal"]
    if not re.fullmatch("nxwater[a-z0-9]{6,12}", db) or principal != f"arn:aws:iam::{account}:role/{db}-tools":
        raise RuntimeError("Unexpected resource scope")
    if config["table"] != "water_claims" or config["filter"] != "eu_claims":
        raise RuntimeError("Unexpected table or filter")

    def aws(*args):
        return subprocess.check_output(
            ["aws", *args, "--region",config["region"],"--output","json","--no-cli-pager"],text=True)

    if json.loads(aws("sts","get-caller-identity"))["Account"] != account:
        raise RuntimeError("Unexpected account")
    target = {"DataLakePrincipalIdentifier":principal}
    table = {"Table":{"CatalogId":account,"DatabaseName":db,"Name":config["table"]}}
    flt = {"DataCellsFilter":{"TableCatalogId":account,"DatabaseName":db,
                              "TableName":config["table"],"Name":config["filter"]}}

    def granted():
        entries = json.loads(aws("lakeformation","list-permissions","--resource",json.dumps(table),
                                 "--include-related","TRUE"))["PrincipalResourcePermissions"]
        matches = [e for e in entries if e.get("Principal")==target]
        for entry in matches:
            if (entry["Resource"] != flt or entry["Permissions"] != ["SELECT"]
                    or entry.get("PermissionsWithGrantOption")):
                raise RuntimeError("Unexpected existing permissions for the tools role")
        return bool(matches)

    if action not in ("grant","revoke"):
        raise ValueError("Expected grant or revoke")
    expected = action == "grant"
    if granted() != expected:
        aws("lakeformation",action+"-permissions","--principal",json.dumps(target),
            "--resource",json.dumps(flt),"--permissions","SELECT")
    for delay in (0,1,2,4,8):
        time.sleep(delay)
        if granted() == expected:
            print("EU claims filter grant present" if expected else "EU claims filter grant absent")
            return
    raise RuntimeError("Filter grant did not converge")


if __name__ == "__main__":
    run(sys.argv[1],json.loads(sys.argv[2]))
