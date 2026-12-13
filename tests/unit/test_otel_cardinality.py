"""Unit tests for OpenTelemetry Level 7 trace propagation and cardinality guard (POP_T_048)."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from fow_platform.api import create_app
from fow_platform.db import InMemoryCaseRepository
from fow_platform.observability import (
    CardinalityViolationError,
    LowCardinalityMetricsRegistry,
    TraceContext,
    format_correlated_log,
)
from fow_platform.shield import (
    LocalDemoOidcIssuer,
    OidcSettings,
    OidcVerifier,
    RbacGuard,
    RbacPolicy,
)


def test_metrics_registry_blocks_high_cardinality_labels() -> None:
    reg = LowCardinalityMetricsRegistry()
    reg.inc(
        "fow_actions_total",
        {"action_type": "APPROVE_FISCAL_CORRECTION", "status_class": "2xx", "role": "approver"},
    )
    rendered = reg.render_prometheus()
    assert 'action_type="APPROVE_FISCAL_CORRECTION"' in rendered

    for bad_label in ("user_id", "tenant_id", "case_id", "request_id", "sub"):
        with pytest.raises(CardinalityViolationError):
            reg.inc("fow_actions_total", {bad_label: "unbounded-value"})


def test_w3c_traceparent_propagation_and_correlated_log() -> None:
    incoming = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    parent = TraceContext.parse_or_create(incoming)
    assert parent.to_header() == incoming

    child = parent.child_span()
    assert child.trace_id == parent.trace_id
    assert child.span_id != parent.span_id

    log_line = format_correlated_log(
        "info", "fow-worker", "Dispatched ERP writeback", child, tenant_id=str(uuid4())
    )
    parsed = json.loads(log_line)
    assert parsed["trace_id"] == parent.trace_id
    assert parsed["span_id"] == child.span_id
    assert "tenant_id" in parsed


def test_api_metrics_endpoint_and_traceparent_header() -> None:
    issuer = LocalDemoOidcIssuer("https://auth.test", "fow-api", app_env="local_demo")
    verifier = OidcVerifier(
        OidcSettings(
            "https://auth.test", "fow-api", app_env="local_demo", static_jwks=issuer.jwks()
        )
    )
    guard = RbacGuard(RbacPolicy.from_yaml(Path("catalog/rbac_policies.yaml"), base_dir=Path(".")))
    app = create_app(verifier, guard, InMemoryCaseRepository())
    client = TestClient(app)

    incoming = "00-11111111111111111111111111111111-2222222222222222-01"
    resp = client.get("/healthz", headers={"traceparent": incoming})
    assert resp.status_code == 200
    assert resp.headers["traceparent"] == incoming

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert 'fow_http_requests_total{service="api",status_class="2xx"}' in metrics_resp.text
    assert "user_id" not in metrics_resp.text
    assert "tenant_id" not in metrics_resp.text
