"""Offline checks. Run python -m unittest discover -s gateway from the checkout."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import client
import verify


def rpc(data, status=200):
    return SimpleNamespace(status_code=status, content=json.dumps(data).encode())


def reply(result):
    return rpc({"jsonrpc": "2.0", "id": "test", "result": result})


def part(message):
    return [{"type": "text", "text": message}]


class TestResponses(unittest.TestCase):
    def test_gateway_protocol_denial(self):
        for code in (-32002, -20001):
            message = "Tool Execution Denied: Tool call not allowed due to policy enforcement [No policy applies to the request.]"
            for detail, expected in [(message, client.PermissionDenied),
                                     ("Policy Evaluation Internal Failure", client.GatewayError)]:
                body = {"id": "test", "jsonrpc": "2.0", "error": {"code": code, "message": detail}}
                with self.assertRaises(expected):
                    client._decode(rpc(body), "test")

    def test_match(self):
        for result in [{"content": part('{"approved": false}'), "isError": False},
                       {"structuredContent": {"approved": False}}]:
            self.assertEqual(client._decode(reply(result), "test"), {"approved": False})

    def test_only_confirmed_pdp_denial(self):
        result = {"isError": True, "content": part(
            "AuthorizeActionException - Tool Execution Denied: Tool call not allowed "
            "due to policy enforcement [No policy applies to the request (denied by default).]")}
        with self.assertRaises(client.PermissionDenied):
            client._decode(reply(result), "test")

    def test_error_is_never_approval_or_business_denial(self):
        cases = [
            rpc({}, 403), rpc({}, 409), rpc({}, 500),
            rpc({"id": "test", "jsonrpc": "2.0", "error": {"code": -32000}}),
            rpc({"id": "wrong", "jsonrpc": "2.0", "result": {"structuredContent": {"approved": True}}}),
            reply({"isError": True, "content": part("Tool Execution Denied: Policy Evaluation Internal Failure")}),
            reply({"isError": True, "content": part('{"approved":true}')}),
            reply({"content": part('{"error":"timed out"}')}),
            reply({"content": part("malformed")}), reply({}),
        ]
        for response in cases:
            with self.subTest(response=response), self.assertRaises(client.GatewayError):
                client._decode(response, "test")

    @patch("client.boto3.Session")
    def test_reject_invalid_call_before_credentials(self, session):
        url = "https://claims-a123bc456d.gateway.bedrock-agentcore.eu-west-1.amazonaws.com/mcp"
        for endpoint, sid, tool, amount in [
                (url, "bad_id", "issue_payout", 1),
                (url, "abc123", "approve", 1),
                (url, "abc123", "issue_payout", True),
                (url, "abc123", "issue_payout", -1),
                (url, "abc123", "issue_payout", 0.01),
                (url.replace("https:", "http:"), "abc123", "issue_payout", 1)]:
            with self.assertRaises((ValueError, client.GatewayError)):
                client.call(endpoint, "eu-west-1", sid, tool, "water", amount)
        session.assert_not_called()

    def test_tool_surface(self):
        self.assertEqual(set(verify.TOOLS), client.TOOLS)
        self.assertEqual(verify.schema()["actions"].count("appliesTo"), len(client.TOOLS))

    def test_refuse_incomplete_policy_sets(self):
        incomplete = SimpleNamespace(list_policies=lambda **kwargs: {"policies": []})
        with self.assertRaises(ValueError):
            verify.read_rules(incomplete, "fake")
