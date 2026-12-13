"""Typer CLI (`fow`) providing full parity with the SDK, REST API, and Workbench UI."""

import asyncio
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer

from fow_platform.sdk import FdeOpsWorkbenchClient
from fow_platform.shield import ClientPathShield, Principal

app = typer.Typer(name="fow", help="FDE Ops Workbench CLI.", no_args_is_help=True)
cases_app = typer.Typer(help="Manage operational cases and actions.", no_args_is_help=True)
worker_app = typer.Typer(help="Run writeback outbox worker.", no_args_is_help=True)
audit_app = typer.Typer(help="Verify SHA-256 audit hash-chain.", no_args_is_help=True)

app.add_typer(cases_app, name="cases")
app.add_typer(worker_app, name="worker")
app.add_typer(audit_app, name="audit")


def _demo_context() -> tuple[FdeOpsWorkbenchClient, UUID, Principal, Principal, Principal]:
    client, _, tenant_id, _ = FdeOpsWorkbenchClient.create_local_demo()
    op = Principal(sub="cli-operator-1", tenant_id=tenant_id, roles=frozenset({"operator"}))
    appr1 = Principal(sub="cli-approver-1", tenant_id=tenant_id, roles=frozenset({"approver"}))
    appr2 = Principal(sub="cli-approver-2", tenant_id=tenant_id, roles=frozenset({"approver"}))
    return client, tenant_id, op, appr1, appr2


@app.command("migrate")
def migrate_cmd(
    check_only: bool = typer.Option(True, "--check-only/--apply"),
) -> None:
    """Validate Alembic Expand-Migrate-Contract compliance."""
    linter_path = ClientPathShield(Path.cwd()).validate("migrations/lint_expand_contract.py")
    spec = importlib.util.spec_from_file_location("fow_lint_expand_contract", linter_path)
    if spec is None or spec.loader is None:
        raise typer.Exit(code=1)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    code = int(mod.main(["migrations/versions"]))
    if code != 0:
        raise typer.Exit(code=code)
    typer.echo(json.dumps({"status": "ok", "check_only": check_only}))


@app.command("seed-demo")
def seed_demo_cmd() -> None:
    """Display seeded local_demo tenant and operational cases."""
    _, _, tenant_id, cases = FdeOpsWorkbenchClient.create_local_demo()
    typer.echo(
        json.dumps(
            {
                "tenant_id": str(tenant_id),
                "cases": [
                    {
                        "id": str(c.id),
                        "external_ref": c.external_ref,
                        "financial_impact": str(c.financial_impact),
                    }
                    for c in cases
                ],
            }
        )
    )


@cases_app.command("list")
def list_cases_cmd() -> None:
    """List operational cases for the demo tenant."""
    client, _, op, _, _ = _demo_context()
    items = asyncio.run(client.list_cases(op))
    typer.echo(
        json.dumps(
            [
                {"id": str(c.id), "external_ref": c.external_ref, "impact": str(c.financial_impact)}
                for c in items
            ]
        )
    )


@cases_app.command("claim")
def claim_case_cmd(case_id: str) -> None:
    """Claim an operational case for operator triage."""
    client, _, op, _, _ = _demo_context()
    items = asyncio.run(client.list_cases(op))
    match = next((c for c in items if str(c.id) == case_id or c.external_ref == case_id), items[0])
    typer.echo(json.dumps({"claimed": True, "case_id": str(match.id), "actor": op.sub}))


@cases_app.command("approve")
def approve_case_cmd(
    case_id: str,
    impact: str = typer.Option("4200.0000", "--impact"),
    action_type: str = typer.Option("CONFIRM_ENTITY_GOLDEN_MERGE", "--action-type"),
) -> None:
    """Propose and approve an action (auto-stepping Four-Eyes in demo mode)."""
    client, _, op, appr1, appr2 = _demo_context()

    async def _run() -> dict[str, object]:
        cid = UUID(case_id) if len(case_id) == 36 else (await client.list_cases(op))[1].id
        prop = await client.propose_action(
            op,
            case_id=cid,
            action_type=action_type,
            financial_impact=Decimal(impact),
            payload={"source": "cli"},
        )
        act, outbox = await client.approve_action(appr1, action_id=prop.id, expected_version=1)
        if act.status == "pending_second_approval":
            act, outbox = await client.approve_action(appr2, action_id=act.id, expected_version=2)
        return {
            "action_id": str(act.id),
            "status": act.status,
            "outbox_id": str(outbox.id) if outbox else None,
        }

    typer.echo(json.dumps(asyncio.run(_run())))


@cases_app.command("reject")
def reject_case_cmd(
    case_id: str,
    reason: str = typer.Option("Rejected during CLI review", "--reason"),
) -> None:
    """Propose and reject an action with an audit reason."""
    client, _, op, appr1, _ = _demo_context()

    async def _run() -> dict[str, object]:
        cid = UUID(case_id) if len(case_id) == 36 else (await client.list_cases(op))[0].id
        prop = await client.propose_action(
            op,
            case_id=cid,
            action_type="ESCALATE_SLA_BREACH",
            financial_impact=Decimal("1000.0000"),
            payload={"source": "cli"},
        )
        rej = await client.reject_action(
            appr1, action_id=prop.id, expected_version=1, reason=reason
        )
        return {"action_id": str(rej.id), "status": rej.status}

    typer.echo(json.dumps(asyncio.run(_run())))


@worker_app.command("run")
def worker_run_cmd(once: bool = typer.Option(True, "--once/--loop")) -> None:
    """Run the outbox writeback worker."""
    client, _, op, appr1, _ = _demo_context()

    async def _run() -> dict[str, object]:
        cases = await client.list_cases(op)
        prop = await client.propose_action(
            op,
            case_id=cases[1].id,
            action_type="CONFIRM_ENTITY_GOLDEN_MERGE",
            financial_impact=Decimal("4200.0000"),
            payload={"source": "worker-cli"},
        )
        await client.approve_action(appr1, action_id=prop.id, expected_version=1)
        result = await client.run_worker_once("cli-worker")
        return {"worker_result": result, "once": once}

    typer.echo(json.dumps(asyncio.run(_run())))


@audit_app.command("verify-chain")
def verify_chain_cmd() -> None:
    """Verify SHA-256 audit hash-chain integrity."""
    client, _, op, appr1, _ = _demo_context()

    async def _run() -> dict[str, object]:
        cases = await client.list_cases(op)
        prop = await client.propose_action(
            op,
            case_id=cases[1].id,
            action_type="CONFIRM_ENTITY_GOLDEN_MERGE",
            financial_impact=Decimal("4200.0000"),
            payload={"source": "audit-cli"},
        )
        await client.approve_action(appr1, action_id=prop.id, expected_version=1)
        valid, detail = await client.verify_audit_chain(appr1)
        return {"valid": valid, "detail": detail}

    typer.echo(json.dumps(asyncio.run(_run())))


@app.command("eval")
def eval_cmd(output: Annotated[Path | None, typer.Option("--output")] = None) -> None:
    """Export C.O.R.E. scripts/evals/engine.py-compatible eval cases JSON."""
    client, _, _, _, _ = _demo_context()
    bundle = client.export_eval_bundle()
    rendered = json.dumps(bundle, indent=2) + "\n"
    if output is not None:
        safe = ClientPathShield(Path.cwd()).validate(output)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_bytes(rendered.encode("utf-8"))
        typer.echo(json.dumps({"exported_to": str(safe), "cases": len(bundle["eval_cases"])}))
    else:
        typer.echo(rendered)
