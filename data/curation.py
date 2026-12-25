"""Operations-only workflow for one synthetic feedback flag, bound to one disposable graph."""
import argparse
import json
from pathlib import Path
import re
import time
import boto3

from context_setup import BASE, STATE, store

RECEIPT = BASE / "claims-curation.json"
HOLD = Path(__file__).with_name("hold_direct.cedar").read_text().strip()
NODE = "https://ontology.context.aws.dev/retrievalInstruction:default"
TEXT = ("For W-17 questions, distinguish resulting water damage from the cost of replacing the failed pipe. "
        "With E07 active, W-17 covers resulting water damage from a sudden burst pipe. "
        "The cost of replacing the failed pipe is excluded. "
        "If the coverage evidence is missing, refer the question to an adjuster.")
OPS = [{"update":{"entity":{"nodeId":NODE},"properties":{
    "nodeType":{"stringValue":"AWS::CONTEXT::RETRIEVAL_INSTRUCTION"},
    "retrievalInstructionId":{"stringValue":"default"},
    "retrievalInstructionText":{"stringValue":TEXT}}}}]


def check_feedback(case, decision, receipt):
    # No free-form manager comments, identifiers or customer details enter the change.
    if not (case.get("state")=="POSTED" and case.get("feedback") is True and case.get("manager") is True
            and case.get("claim_id")=="WATER-4200" and case.get("amount_cents")==420000
            and case.get("session") and case.get("revision")=="W17-E07-v1"
            and decision.get("verdict")=="approve" and decision.get("manager")
            and case.get("analyst") and decision["manager"]!=case["analyst"]
            and receipt.get("manager") is True and str(receipt.get("receipt","")).startswith("SIM-")
            and all(case.get(k) is not None and case[k]==decision.get(k)==receipt.get(k)
                    for k in ("claim_id","amount_cents","session","revision"))):
        raise RuntimeError("Require a posted WATER-4200 case, linked approval, simulated receipt and feedback flag")


def items(method,**kwargs):
    while True:
        response=method(**kwargs)
        yield from response["items"]
        if not response.get("nextToken"):
            return
        kwargs["nextToken"]=response["nextToken"]


class Curation:
    def __init__(self):
        cfg=json.loads((BASE/"context-config.json").read_text())
        graph=json.loads(STATE.read_text())
        self.name=cfg["database"]
        if not re.fullmatch("nxwater[a-z0-9]{6,12}",self.name) or graph["name"]!=self.name or graph.get("closed"):
            raise RuntimeError("Expected an open synthetic lab")
        self.s=boto3.Session(region_name=cfg["region"])
        if self.s.client("sts").get_caller_identity()["Account"]!=cfg["account"]:
            raise RuntimeError("Account mismatch")
        self.ctx=self.s.client("context")
        self.cfg=cfg
        self.graph={"agentContextId":graph["graph"]}
        obj=self.ctx.get_agent_context(**self.graph)
        connection=self.ctx.get_connection(connectionId=graph["conn"])
        self.connection=connection["arn"]
        if (obj["name"]!=self.name or obj["arn"]!=graph["arn"] or obj["status"]!="ACTIVE"
                or connection["name"]!=self.name or len(obj["connectionMappings"])!=1
                or obj["connectionMappings"][0]["connectionId"] not in (connection["id"], connection["arn"])):
            raise RuntimeError("Expected this lab's active Agent Context and its one connection")
        self.local=json.loads(RECEIPT.read_text()) if RECEIPT.exists() else {"arn":obj["arn"]}
        if self.local["arn"]!=obj["arn"]:
            raise RuntimeError("Curation record refers to a different graph")

    def mark(self,**values):
        self.local.update(values)
        store(RECEIPT,self.local)

    def iam(self):
        """Render review examples privately. Do not assign new access."""
        self.gate()
        tables = [f'arn:aws:dynamodb:{self.cfg["region"]}:{self.cfg["account"]}:table/{self.name}-{suffix}'
                  for suffix in ("cases","decisions","ledger")]
        for mode, write in (("proposer", "CreateChangeSet"), ("reviewer", "AcceptCurationProposal")):
            doc = {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect":"Allow", "Action":["context:"+action for action in (
                        "GetAgentContext","GetCurationProposal","GetChangeSet","ListChangeSetOperations",
                        "ListCurationPolicies","ListCurationProposals","SearchAgentContext",write)],
                     "Resource":self.local["arn"]},
                    {"Effect":"Allow","Action":"context:GetConnection","Resource":self.connection},
                    {"Effect":"Allow","Action":"context:GetCurationPolicy","Resource":self.local["policy_arn"]},
                    {"Effect":"Allow","Action":"dynamodb:GetItem","Resource":tables,
                     "Condition":{"ForAllValues:StringEquals":{"dynamodb:LeadingKeys":["WATER-4200"]}}}
                ]
            }
            store(BASE/("curation-"+mode+".json"),doc)
        print("Rendered proposer and reviewer policy examples under .private. No assignments changed.")

    def verify_case(self):
        db=self.s.resource("dynamodb")
        def read(suffix):
            return db.Table(self.name+"-"+suffix).get_item(
                Key={"claim_id":"WATER-4200"},ConsistentRead=True).get("Item",{})
        check_feedback(read("cases"),read("decisions"),read("ledger"))

    def attached(self):
        return any(p["id"]==self.local["policy"] and p["status"]=="ACTIVE"
                   for p in items(self.ctx.list_curation_policies,**self.graph))

    def policy(self):
        doc=self.ctx.get_curation_policy(curationPolicyId=self.local["policy"])
        if doc["name"]!=self.name+"-review" or doc["arn"]!=self.local["policy_arn"]:
            raise RuntimeError("Policy mismatch")
        return doc

    def prepare(self):
        c=self.ctx
        if not self.local.get("policy"):
            doc=c.create_curation_policy(name=self.name+"-review",clientToken=self.name+"-review",
                policyDocument=HOLD,autoRejectAfterSeconds=86400,
                tags={"Project":self.name,"Environment":"synthetic","Owner":"claims-lab","Lifecycle":"ephemeral"})
            self.mark(policy=doc["id"],policy_arn=doc["arn"])
        doc=self.policy()
        if doc["policyDocument"].strip()!=HOLD:
            raise RuntimeError("Unexpected policy")
        if doc["status"]=="DRAFT":
            c.create_curation_policy_version(curationPolicyId=doc["id"],revisionId=doc["revisionId"],
                                             clientToken=self.name+"-active")
        if not self.attached():
            c.associate_curation_policy(**self.graph,curationPolicyId=doc["id"])
        self.gate()
        print("Review required for direct changes on this graph")

    def gate(self):
        doc=self.policy()
        if doc["status"]!="ACTIVE" or not self.attached():
            raise RuntimeError("Review gate not active")
        version=self.ctx.get_curation_policy(curationPolicyId=self.local["policy"],version=doc["lastPublishedVersion"])
        if version["policyDocument"].strip()!=HOLD:
            raise RuntimeError("Review gate changed")

    def instruction(self):
        result=self.ctx.search_agent_context(**self.graph,query="retrieval instruction",
            searchType="SEMANTIC",maxResults=1,
            filter={"equalTo":{"key":"entityId","value":{"stringValue":NODE}}})
        if not result["items"]:
            return None
        return result["items"][0]["properties"]["retrievalInstructionText"]["stringValue"]

    def changes(self):
        return dict(self.graph,changeSetId=self.local["change"])

    def submit(self):
        self.verify_case()
        self.gate()
        if not self.local.get("change"):
            if self.instruction() is not None:
                raise RuntimeError("Refusing to overwrite an existing instruction")
            change=self.ctx.create_change_set(**self.graph,operations=OPS,clientToken=self.name+"-suggestion")
            self.mark(change=change["id"])
        for _ in range(12):
            change=self.ctx.get_change_set(**self.changes())
            if change["status"]=="PENDING":
                for p in items(self.ctx.list_curation_proposals,**self.graph,status="PENDING_REVIEW"):
                    if p["changeSetId"]==self.local["change"]:
                        self.mark(proposal=p["id"])
                        print("PENDING_REVIEW. Run review to inspect the proposed clarification.")
                        return
            elif change["status"] in ("PUBLISHED","FAILED","SUPPRESSED"):
                raise RuntimeError("Expected PENDING, found "+change["status"])
            time.sleep(2)
        raise TimeoutError("Check status and retry propose")

    def held(self):
        p=self.ctx.get_curation_proposal(**self.graph,curationProposalId=self.local["proposal"])
        if (p["status"]!="PENDING_REVIEW" or p["changeSetId"]!=self.local["change"] or
                p["generatedBy"]!="DIRECT_MODIFICATION"):
            raise RuntimeError("Unexpected proposal or status")
        ops=list(items(self.ctx.list_change_set_operations,**self.changes()))
        # Context materialized this update to an absent entity as a full put.
        # Require the exact same single node and every property in either case.
        materialized=[{"put": OPS[0]["update"]}]
        if ops!=OPS and (ops!=materialized or self.instruction() is not None):
            raise RuntimeError("Operations changed. Do not approve.")
        return p

    def review(self):
        self.verify_case()
        self.gate()
        proposal=self.held()
        self.mark(reviewed=proposal["revisionId"])
        print("Target: synthetic W-17 retrieval instructions, previously absent")
        print(TEXT)
        print("Revision:",proposal["revisionId"])

    def publish(self,revision):
        self.verify_case()
        self.gate()
        p=self.held()
        if not revision or revision!=self.local.get("reviewed") or revision!=p["revisionId"]:
            raise RuntimeError("Supply the exact revision printed by review")
        if self.instruction() is not None:
            raise RuntimeError("Refusing to overwrite an existing instruction")
        result=self.ctx.accept_curation_proposal(**self.graph,curationProposalId=p["id"],
            revisionId=revision,clientToken=self.name+"-approved")
        print("Acceptance",result["status"],"Check status until PUBLISHED and searchable.")

    def status(self):
        if not self.local.get("policy"):
            print("No policy created by this helper")
            return
        policy=self.policy()
        print("Review policy",policy["status"],"attached",self.attached())
        if self.local.get("change"):
            print("Change set", self.ctx.get_change_set(**self.changes())["status"])
        if self.local.get("proposal"):
            p=self.ctx.get_curation_proposal(**self.graph,curationProposalId=self.local["proposal"])
            print("Proposal",p["status"])
        current=self.instruction()
        if current is not None and current!=TEXT:
            raise RuntimeError("Unexpected retrieval instructions")
        print("Exact clarification searchable",current==TEXT)

    def cleanup(self):
        if not self.local.get("policy") or self.local.get("closed"):
            print("No active helper policy recorded")
            return
        if self.local.get("change"):
            status=self.ctx.get_change_set(**self.changes())["status"]
            if status=="PENDING":
                if not self.local.get("proposal"):
                    matches=[p["id"] for p in items(self.ctx.list_curation_proposals,**self.graph,status="PENDING_REVIEW")
                             if p["changeSetId"]==self.local["change"]]
                    if len(matches)!=1:
                        raise RuntimeError("Check the outstanding proposal before cleanup")
                    self.mark(proposal=matches[0])
                p=self.held()
                self.ctx.reject_curation_proposal(**self.graph,curationProposalId=p["id"],
                    revisionId=p["revisionId"],clientToken=self.name+"-rejected")
            elif status not in ("SUPPRESSED","PUBLISHED","FAILED"):
                raise RuntimeError("Check status and wait until the change has finished")
        doc=self.policy()
        if doc["status"]!="DELETED":
            if self.attached():
                self.ctx.disassociate_curation_policy(**self.graph,curationPolicyId=doc["id"])
            self.ctx.delete_curation_policy(curationPolicyId=doc["id"])
        if self.attached() or self.policy()["status"]!="DELETED":
            raise RuntimeError("Check whether the temporary policy was deleted")
        self.mark(closed=True)
        print("Review policy DELETED. Now remove the disposable graph and its instructions using context_setup.py cleanup.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","iam","propose","review","publish","status","cleanup"))
    parser.add_argument("--revision")
    args=parser.parse_args()
    op=Curation()
    if args.action=="publish":
        op.publish(args.revision)
    elif args.action=="propose":
        op.submit()
    else:
        getattr(op,args.action)()
