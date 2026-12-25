"""SigV4-signed direct tools/call for an IAM AgentCore gateway. No automatic retries."""
import json
import re
import uuid
from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.httpsession import URLLib3Session


class PermissionDenied(Exception):
    """The policy engine refused an action. This is never proof of approval."""


class GatewayError(Exception):
    """An unconfirmed decision, gateway failure or target error. Stop processing."""


TOOLS = {"get_claim_schema", "run_governed_query", "request_manager_approval",
         "issue_payout", "record_approval"}


def _decode(response, request_id):
    """Reject transport, protocol and execution errors before interpreting data."""
    if response.status_code != 200:
        raise GatewayError(f"Gateway HTTP {response.status_code}")
    try:
        rpc = json.loads(response.content)
        if rpc["id"] != request_id or rpc.get("jsonrpc") != "2.0":
            raise GatewayError("Unexpected gateway response ID or version")
        if "error" in rpc:
            err = rpc["error"]
            if (err.get("code") in (-32002, -20001) and "result" not in rpc and
                    err.get("message", "").startswith(
                        "Tool Execution Denied: Tool call not allowed due to policy enforcement")):
                raise PermissionDenied("Gateway policy denied the tool call")
            raise GatewayError(f"MCP failure {rpc['error'].get('code')}")
        result = rpc["result"]
        if result.get("isError") is True:
            detail = result["content"][0]["text"]
            if ("Tool Execution Denied" in detail and
                    "not allowed due to policy enforcement" in detail):
                raise PermissionDenied("Gateway policy denied the tool call")
            raise GatewayError("MCP target or policy evaluation failed")
        if result.get("isError", False) is not False:
            raise GatewayError("Invalid MCP result")
        if "structuredContent" in result:
            data = result["structuredContent"]
        else:
            part, = result["content"]
            if part["type"] != "text":
                raise GatewayError("Unexpected tool result format")
            data = json.loads(part["text"])
        if not isinstance(data, dict) or not data or data.get("error") or data.get("errorMessage") or data.get("ok") is False:
            raise GatewayError("Tool did not return valid claim data")
        return data
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
        raise GatewayError("Invalid MCP response") from error


def call(gateway_url, region, session_id, tool, claim_id, amount_cents):
    """Use the SAME server-side policy session ID for every call on one immutable claim."""
    url = urlsplit(gateway_url)
    if (url.scheme != "https" or not url.netloc.endswith(f".gateway.bedrock-agentcore.{region}.amazonaws.com")
            or url.username or url.path != "/mcp" or url.query or url.fragment):
        raise GatewayError("Expected the configured AgentCore MCP URL")
    if tool not in TOOLS or not isinstance(claim_id, str) or not claim_id:
        raise ValueError("Invalid tool or claim")
    if type(amount_cents) is not int or amount_cents <= 0:
        raise ValueError("Use a positive integer in cents")
    if not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", session_id):
        raise ValueError("Use a server-generated policy session UUID")
    request_id = str(uuid.uuid4())
    payload = {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
               "params": {"name": "Claims___" + tool,
                          "arguments": {"claim_id": claim_id, "amount_cents": amount_cents}}}
    req = AWSRequest(method="POST", url=gateway_url, data=json.dumps(payload).encode(),
                     headers={"Content-Type": "application/json",
                              "Accept": "application/json, text/event-stream",
                              "x-amzn-bedrock-agentcore-policy-session-id": session_id})
    try:
        creds = boto3.Session().get_credentials().get_frozen_credentials()
        SigV4Auth(creds, "bedrock-agentcore", region).add_auth(req)
        response = URLLib3Session(timeout=(4, 45)).send(req.prepare())
    except Exception as error:
        raise GatewayError("Gateway transport or authentication failure") from error
    return _decode(response, request_id)
