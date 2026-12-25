"""Local guardrail checks. No AWS credentials required."""
import unittest
from unittest.mock import MagicMock
from botocore.session import Session
from botocore.validate import validate_parameters
from curation import Curation, OPS, HOLD, check_feedback

class CurationTests(unittest.TestCase):
    def setUp(self):
        base = dict(claim_id="WATER-4200", amount_cents=420000, session="a", revision="W17-E07-v1")
        self.case = dict(base, state="POSTED", analyst="analyst", feedback=True, manager=True)
        self.decision = dict(base, manager="manager", verdict="approve")
        self.receipt = dict(base, receipt="SIM-EXAMPLE", manager=True)

    def test_exact_case(self):
        check_feedback(self.case,self.decision,self.receipt)
        for key,bad in (("feedback",False), ("state","RUNNING"), ("manager",False), ("session","b")):
            with self.assertRaises(RuntimeError):
                check_feedback({**self.case,key:bad}, self.decision,self.receipt)

    def test_wrong_approval(self):
        for key,bad in (("manager","analyst"), ("verdict","reject"), ("amount_cents",180000)):
            with self.assertRaises(RuntimeError):
                check_feedback(self.case,{**self.decision,key:bad},self.receipt)

    def test_wrong_receipt(self):
        for key,bad in (("receipt",""), ("manager",False), ("revision","changed")):
            with self.assertRaises(RuntimeError):
                check_feedback(self.case,self.decision,{**self.receipt,key:bad})

    def test_exact_operation(self):
        op=Curation.__new__(Curation)
        op.ctx=MagicMock()
        op.graph={"agentContextId":"graph"}
        op.local={"change":"change", "proposal":"pending"}
        op.ctx.get_curation_proposal.return_value=dict(status="PENDING_REVIEW",changeSetId="change",
                                                       generatedBy="DIRECT_MODIFICATION")
        op.ctx.list_change_set_operations.return_value={"items":OPS}
        self.assertEqual(op.held()["status"],"PENDING_REVIEW")
        op.ctx.list_change_set_operations.return_value={"items":[{"put": OPS[0]["update"]}]}
        op.instruction=MagicMock(return_value=None)
        self.assertEqual(op.held()["status"],"PENDING_REVIEW")
        op.instruction.return_value="existing guidance"
        with self.assertRaises(RuntimeError):
            op.held()
        op.ctx.list_change_set_operations.return_value={"items":OPS+[{"delete":{}}]}
        with self.assertRaises(RuntimeError):
            op.held()

    def test_stale_review(self):
        op=Curation.__new__(Curation)
        op.ctx=MagicMock()
        op.verify_case=op.gate=MagicMock()
        op.local={"reviewed":"old"}
        op.held=MagicMock(return_value={"revisionId":"new"})
        for value in (None,"new","old"):
            with self.assertRaises(RuntimeError):
                op.publish(value)
        op.ctx.accept_curation_proposal.assert_not_called()

    def test_sdk_shapes(self):
        service=Session().get_service_model("context")
        validate_parameters({"agentContextId":"graph","operations":OPS},
                            service.operation_model("CreateChangeSet").input_shape)
        validate_parameters({"name":"example","policyDocument":HOLD,"autoRejectAfterSeconds":86400},
                            service.operation_model("CreateCurationPolicy").input_shape)


if __name__ == "__main__":
    unittest.main()
