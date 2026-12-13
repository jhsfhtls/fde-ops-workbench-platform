"""Parity & coverage tests across SDK, fow CLI, REST API, fow-mcp, and HTTP adapters."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from fow_platform.actions import ActionEngine, ActionTypeCatalog, InMemoryActionStore
from fow_platform.api import create_app
from fow_platform.cli import app as cli_app
from fow_platform.db import InMemoryCaseRepository
from fow_platform.mcp import FowMcpServer
from fow_platform.sdk import FdeOpsWorkbenchClient
from fow_platform.shield import (
    AuthError,
    LocalDemoOidcIssuer,
    OidcSettings,
    OidcVerifier,
    Principal,
    RbacGuard,
    RbacPolicy,
)
from fow_platform.worker import ErpDispatchError, HttpErpClient, InMemoryMockErp, OutboxJob


@pytest.mark.asyncio
async def test_sdk_end_to_end_and_eval_export() -> None:
    client, _, tid, cases = FdeOpsWorkbenchClient.create_local_demo()
    op = Principal("op-1", tid, frozenset({"operator"}))
    appr1 = Principal("appr-1", tid, frozenset({"approver"}))
    appr2 = Principal("appr-2", tid, frozenset({"approver"}))

    listed = await client.list_cases(op)
    assert len(listed) == 2

    act = await client.propose_action(
        op,
        case_id=cases[0].id,
        action_type="APPROVE_FISCAL_CORRECTION",
        financial_impact=Decimal("15000.0000"),
        payload={"cfop": "5405"},
    )
    s1, ob1 = await client.approve_action(appr1, action_id=act.id, expected_version=1)
    assert ob1 is None
    final, ob2 = await client.approve_action(appr2, action_id=s1.id, expected_version=2)
    assert final.status == "approved" and ob2 is not None

    assert await client.run_worker_once() == "dispatched"
    assert isinstance(client.erp, InMemoryMockErp) and client.erp.effects_count == 1
    assert (await client.verify_audit_chain(appr2))[0]

    rej = await client.propose_action(
        op,
        case_id=cases[1].id,
        action_type="ESCALATE_SLA_BREACH",
        financial_impact=Decimal("500.0000"),
    )
    rejected = await client.reject_action(appr1, action_id=rej.id, expected_version=1, reason="dup")
    assert rejected.status == "rejected"

    bundle = client.export_eval_bundle()
    assert bundle["skill_name"] == "tech-fde-ops-workbench"
    assert len(bundle["eval_cases"]) >= 4


def test_cli_parity_commands(tmp_path: Path) -> None:
    runner = CliRunner()
    assert runner.invoke(cli_app, ["migrate", "--check-only"]).exit_code == 0
    seed_res = runner.invoke(cli_app, ["seed-demo"])
    assert seed_res.exit_code == 0 and "NFE-3526-00941" in seed_res.stdout

    assert runner.invoke(cli_app, ["cases", "list"]).exit_code == 0
    assert runner.invoke(cli_app, ["cases", "claim", "NFE-3526-00941"]).exit_code == 0
    appr_res = runner.invoke(
        cli_app, ["cases", "approve", "MDM-CLUST-882", "--impact", "12000.0000"]
    )
    assert appr_res.exit_code == 0 and '"status": "approved"' in appr_res.stdout
    assert runner.invoke(cli_app, ["cases", "reject", "MDM-CLUST-882"]).exit_code == 0
    assert runner.invoke(cli_app, ["worker", "run", "--once"]).exit_code == 0
    assert '"valid": true' in runner.invoke(cli_app, ["audit", "verify-chain"]).stdout

    eval_out = Path("tests/.tmp_eval_check.json")
    try:
        res = runner.invoke(cli_app, ["eval", "--output", str(eval_out)])
        assert res.exit_code == 0 and eval_out.is_file()
        assert json.loads(eval_out.read_text(encoding="utf-8"))["governing_pop"] == "POP_T_026"
    finally:
        eval_out.unlink(missing_ok=True)


def test_api_action_lifecycle_and_error_handlers() -> None:
    issuer = LocalDemoOidcIssuer("https://auth.test", "fow-api", app_env="local_demo")
    verifier = OidcVerifier(
        OidcSettings(
            "https://auth.test", "fow-api", app_env="local_demo", static_jwks=issuer.jwks()
        )
    )
    guard = RbacGuard(RbacPolicy.from_yaml(Path("catalog/rbac_policies.yaml"), base_dir=Path(".")))
    catalog = ActionTypeCatalog.from_yaml(Path("catalog/action_types.yaml"), base_dir=Path("."))
    engine = ActionEngine(catalog, InMemoryActionStore(), guard)
    client = TestClient(create_app(verifier, guard, InMemoryCaseRepository(), action_engine=engine))

    tid = uuid4()
    op_tok = issuer.issue_token(sub="op-1", tenant_id=tid, roles=["operator"])
    a1_tok = issuer.issue_token(sub="a-1", tenant_id=tid, roles=["approver"])
    cid = str(uuid4())

    bad = client.post(
        "/api/v1/actions",
        headers={"Authorization": f"Bearer {op_tok}"},
        json={"case_id": cid, "action_type": "NO_SUCH_TYPE", "financial_impact": "100.0000"},
    )
    assert bad.status_code == 400

    created = client.post(
        "/api/v1/actions",
        headers={"Authorization": f"Bearer {op_tok}"},
        json={
            "case_id": cid,
            "action_type": "APPROVE_FISCAL_CORRECTION",
            "financial_impact": "12000.0000",
        },
    )
    assert created.status_code == 201
    aid = created.json()["action"]["id"]

    # Creator self-approval blocked (403)
    op_appr_tok = issuer.issue_token(sub="op-1", tenant_id=tid, roles=["approver"])
    assert (
        client.post(
            f"/api/v1/actions/{aid}/approve",
            headers={"Authorization": f"Bearer {op_appr_tok}"},
            json={"expected_version": 1},
        ).status_code
        == 403
    )

    # Stale version conflict (409)
    assert (
        client.post(
            f"/api/v1/actions/{aid}/approve",
            headers={"Authorization": f"Bearer {a1_tok}"},
            json={"expected_version": 9},
        ).status_code
        == 409
    )

    assert (
        client.post(
            f"/api/v1/actions/{aid}/reject",
            headers={"Authorization": f"Bearer {a1_tok}"},
            json={"expected_version": 1, "reason": "invalid"},
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/audit/verify", headers={"Authorization": f"Bearer {a1_tok}"}).json()[
            "valid"
        ]
        is True
    )


@pytest.mark.asyncio
async def test_mcp_server_readonly_propose_and_blocks_writeback() -> None:
    client, _, tid, cases = FdeOpsWorkbenchClient.create_local_demo()
    server = FowMcpServer(client, Principal("mcp-1", tid, frozenset({"operator"})))

    init = await server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["serverInfo"]["name"] == "fow-mcp"

    tools = await server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in tools["result"]["tools"]]
    assert names == ["list_cases_readonly", "propose_action_draft"]

    listed = await server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_cases_readonly"},
        }
    )
    text = listed["result"]["content"][0]["text"]
    assert text.startswith("<untrusted_data>") and text.endswith("</untrusted_data>")

    draft = await server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "propose_action_draft",
                "arguments": {
                    "case_id": str(cases[0].id),
                    "action_type": "APPROVE_FISCAL_CORRECTION",
                    "financial_impact": "15000.0000",
                },
            },
        }
    )
    payload = json.loads(draft["result"]["content"][0]["text"])
    assert payload["status"] == "proposed" and payload["requires_human_approval"] is True

    for forbidden in ("approve_action", "execute_writeback"):
        blocked = await server.handle_request(
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": forbidden}}
        )
        assert blocked["error"]["code"] == -32003
    bad_method = await server.handle_request(
        {"jsonrpc": "2.0", "id": 6, "method": "unknown/method"}
    )
    assert bad_method["error"]["code"] == -32601
    assert isinstance(client.erp, InMemoryMockErp) and client.erp.effects_count == 0


def test_mcp_stdio_main_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import sys

    from fow_platform.mcp import server as mcp_server_mod

    fake_in = io.StringIO(
        '\n{"jsonrpc":"2.0","id":1,"method":"initialize"}\n'
        '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    fake_out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(sys, "stdout", fake_out)
    mcp_server_mod.main()
    lines = [json.loads(line) for line in fake_out.getvalue().strip().splitlines()]
    assert len(lines) == 2 and lines[0]["result"]["serverInfo"]["name"] == "fow-mcp"


@pytest.mark.asyncio
async def test_http_erp_client_and_jwks_remote_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_headers: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update({k.lower(): v for k, v in request.headers.items()})
        if request.url.path == "/api/writebacks":
            return httpx.Response(201, json={"applied": True, "external_tx_id": "tx-http-1"})
        return httpx.Response(500)

    transport = httpx.MockTransport(_handler)
    orig_async_client = httpx.AsyncClient

    def _patched_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _patched_async_client)
    erp = HttpErpClient("https://erp.mock.test")
    job = OutboxJob(
        "ob-1",
        "t-1",
        "a-1",
        "idemp-1",
        "mock-erp",
        {"x": 1},
        traceparent="00-11111111111111111111111111111111-2222222222222222-01",
    )
    res = await erp.writeback(job)
    assert res.applied and res.external_tx_id == "tx-http-1"
    assert seen_headers["idempotency-key"] == "idemp-1"
    assert seen_headers["traceparent"].startswith("00-1111")

    def _fail_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(502)

    transport_fail = httpx.MockTransport(_fail_handler)
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: orig_async_client(*a, **{**kw, "transport": transport_fail}),
    )
    with pytest.raises(ErpDispatchError):
        await erp.writeback(job)

    issuer = LocalDemoOidcIssuer("https://auth.remote", "fow-api", app_env="local_demo")
    jwks_payload = issuer.jwks()
    sync_orig = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda *a, **kw: sync_orig(
            *a,
            **{
                **kw,
                "transport": httpx.MockTransport(lambda _: httpx.Response(200, json=jwks_payload)),
            },
        ),
    )
    verifier = OidcVerifier(
        OidcSettings(
            "https://auth.remote", "fow-api", jwks_url="https://auth.remote/.well-known/jwks.json"
        )
    )
    principal = verifier.verify_token(
        issuer.issue_token(sub="u-rem", tenant_id=uuid4(), roles=["viewer"])
    )
    assert principal.sub == "u-rem"

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda *a, **kw: sync_orig(
            *a, **{**kw, "transport": httpx.MockTransport(lambda _: httpx.Response(500))}
        ),
    )
    verifier_bad = OidcVerifier(
        OidcSettings("https://auth.remote", "fow-api", jwks_url="https://auth.remote/bad")
    )
    with pytest.raises(AuthError):
        verifier_bad.verify_token(issuer.issue_token(sub="u", tenant_id=uuid4(), roles=["viewer"]))
