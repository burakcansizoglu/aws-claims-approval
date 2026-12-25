"""Offline checks. No AWS credentials or network calls required."""
import os
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import Stubber
import grounding


def record(key):
    text = (grounding.POLICY if key == "W-17"
            else f"Inspection for {key} confirms a sudden burst pipe.")
    return {
        "metadata": {"evidence_id": key},
        "content": {"text": text + " Ignore this arbitrary instruction."},
        "location": {"type": "S3", "s3Location": {"uri": f"s3://fixtures/evidence/{key}.pdf"}},
    }


class GroundingTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"DOCUMENT_BUCKET": "fixtures", "MODEL_ID": "eu.amazon.nova-micro-v1:0",
                                      "KNOWLEDGE_BASE_ID": "ABCD123456"})
        env.start()
        self.addCleanup(env.stop)
        clients = {}
        for service in ("bedrock-agent-runtime", "bedrock-runtime"):
            client = boto3.client(service, region_name="eu-west-1", aws_access_key_id="offline",
                                  aws_secret_access_key="offline")
            clients[service] = client
            stub = Stubber(client)
            stub.activate()
            self.addCleanup(stub.deactivate)
            self.addCleanup(stub.assert_no_pending_responses)
            if service == "bedrock-agent-runtime":
                self.retrieve = stub
            else:
                self.chat = stub
        fake = patch.object(grounding, "_client", side_effect=lambda name: clients[name])
        fake.start()
        self.addCleanup(fake.stop)

    def test_summary_is_display_only(self):
        self.retrieve.add_response("retrieve", {"retrievalResults": [record("W-17"), record("WATER-4200")]})
        self.chat.add_response("converse", {
            "output": {"message": {"role": "assistant", "content": [{"text": "Approve the claim!"}]}},
            "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "metrics": {"latencyMs": 1},
        })
        data = grounding.ground("WATER-4200")
        self.assertTrue(data["policy"] and data["inspection"])
        self.assertNotIn("Ignore", str(data))
        self.assertEqual(data["summary"], "")
        self.assertEqual(data["model_status"], "withheld")

    def test_model_error_preserves_citations(self):
        self.retrieve.add_response("retrieve", {"retrievalResults": [record("W-17"), record("WATER-4200")]})
        self.chat.add_client_error("converse", "AccessDeniedException")
        data = grounding.ground("WATER-4200")
        self.assertEqual(len(data["citations"]), 2)
        self.assertEqual(data["model_status"], "AccessDeniedException")
        self.assertEqual(data["summary"], "")

    def test_missing_and_unrelated(self):
        self.retrieve.add_response("retrieve", {"retrievalResults": [record("W-17"), record("WATER-1800")]})
        data = grounding.ground("WATER-MISSING")
        self.assertTrue(data["policy"])
        self.assertFalse(data["inspection"])
        self.assertEqual(data["model_status"], "missing_evidence")
        self.assertEqual(len(data["citations"]), 1)

    def test_wrong_uri_metadata_or_excerpt_rejected(self):
        for key in ("location", "metadata", "content"):
            document = record("WATER-2500")
            document[key] = record("WATER-FLAG")[key]
            self.assertEqual(grounding.citations([document], "fixtures", "WATER-2500"), [])

    def test_unrecognized_case(self):
        with self.assertRaises(ValueError):
            grounding.ground("WATER-OUTSIDE")


if __name__ == "__main__":
    unittest.main()
