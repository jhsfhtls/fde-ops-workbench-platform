"""Stdio MCP server (`fow-mcp`) enforcing read-only + draft propose_action guardrails."""

from __future__ import annotations

import asyncio
import json
import sys
from decimal import Decimal
from typing import Any
from uuid import UUID

from fow_platform.sdk import FdeOpsWorkbenchClient
from fow_platform.shield import Principal


class FowMcpServer:
    """JSON-RPC 2.0 MCP server exposing read-only cases and draft action proposals only."""

    def __init__(self, client: FdeOpsWorkbenchClient, principal: Principal) -> None:
        self._client = client
        self._principal = principal

    @staticmethod
    def tool_definitions() -> list[dict[str, Any]]:
        """Return only read-only case lookup and draft proposal tools."""
        return [
            {
                "name": "list_cases_readonly",
                "description": "List tenant-scoped operational cases wrapped in <untrusted_data>.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "propose_action_draft",
                "description": (
                    "Create a proposed draft action requiring authenticated human approval."
                ),
                "inputSchema": {
                    "type": "object",
                    "required": ["case_id", "action_type", "financial_impact"],
                    "properties": {
                        "case_id": {"type": "string"},
                        "action_type": {"type": "string"},
                        "financial_impact": {"type": "string"},
                        "payload": {"type": "object"},
                    },
                },
            },
        ]

    async def handle_request(self, request: dict[str, Any]) -> dict[str, Any]:
        """Handle a single JSON-RPC 2.0 request."""
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "fow-mcp", "version": "0.1.0"},
                    "capabilities": {"tools": {}},
                },
            }

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.tool_definitions()}}

        if method == "tools/call":
            tool_name = params.get("name")
            args = params.get("arguments") or {}
            if tool_name == "list_cases_readonly":
                cases = await self._client.list_cases(self._principal)
                body = json.dumps(
                    [
                        {
                            "id": str(c.id),
                            "external_ref": c.external_ref,
                            "financial_impact": str(c.financial_impact),
                            "status": c.status,
                        }
                        for c in cases
                    ]
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": f"<untrusted_data>{body}</untrusted_data>"}
                        ]
                    },
                }

            if tool_name == "propose_action_draft":
                action = await self._client.propose_action(
                    self._principal,
                    case_id=UUID(str(args["case_id"])),
                    action_type=str(args["action_type"]),
                    financial_impact=Decimal(str(args["financial_impact"])),
                    payload=dict(args.get("payload") or {}),
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {
                                        "action_id": str(action.id),
                                        "status": action.status,
                                        "requires_human_approval": True,
                                    }
                                ),
                            }
                        ]
                    },
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32003,
                    "message": (
                        "Direct writeback or approval is forbidden in fow-mcp; "
                        "authenticated human approval required."
                    ),
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unsupported method '{method}'."},
        }


def main() -> None:
    """Run newline-delimited JSON-RPC stdio server."""
    client, _, tenant_id, _ = FdeOpsWorkbenchClient.create_local_demo()
    principal = Principal(sub="mcp-assistant", tenant_id=tenant_id, roles=frozenset({"operator"}))
    server = FowMcpServer(client, principal)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        resp = asyncio.run(server.handle_request(json.loads(line)))
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
