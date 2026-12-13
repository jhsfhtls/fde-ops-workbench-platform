"""FastAPI control plane with OIDC/RBAC guards, OWASP headers, and RLS case reads."""

from collections.abc import Awaitable, Callable
from datetime import UTC
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from fow_platform.actions.engine import (
    ActionConflictError,
    ActionEngine,
    ActionRecord,
    ActionStateError,
    DualControlViolationError,
    UnknownActionTypeError,
)
from fow_platform.db.session import CaseRepository
from fow_platform.observability import LowCardinalityMetricsRegistry, TraceContext
from fow_platform.shield.oidc import AuthError, OidcVerifier, Principal
from fow_platform.shield.rbac import AuthorizationError, RbacGuard, emit_security_event


class ProposeActionRequest(BaseModel):
    """Payload to propose a new operational action."""

    case_id: UUID
    action_type: str
    financial_impact: Decimal
    currency: str = Field(default="BRL", min_length=3, max_length=3)
    payload: dict[str, Any] = Field(default_factory=dict)


class ApproveActionRequest(BaseModel):
    """Payload to approve an action with optimistic lock version."""

    expected_version: int = Field(ge=1)


class RejectActionRequest(BaseModel):
    """Payload to reject an action with reason and optimistic lock version."""

    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1)


def _serialize_action(a: ActionRecord) -> dict[str, object]:
    return {
        "id": str(a.id),
        "tenant_id": str(a.tenant_id),
        "case_id": str(a.case_id),
        "action_type": a.action_type,
        "status": a.status,
        "financial_impact": str(a.financial_impact),
        "currency": a.currency,
        "creator_sub": a.creator_sub,
        "first_approver_sub": a.first_approver_sub,
        "second_approver_sub": a.second_approver_sub,
        "requires_dual_control": a.requires_dual_control,
        "version": a.version,
    }


def create_app(
    oidc_verifier: OidcVerifier,
    rbac_guard: RbacGuard,
    case_repo: CaseRepository,
    action_engine: ActionEngine | None = None,
    metrics_registry: LowCardinalityMetricsRegistry | None = None,
) -> FastAPI:
    """Create configured FastAPI application."""
    app = FastAPI(title="FDE Ops Workbench Control Plane", version="0.1.0")
    metrics = metrics_registry or LowCardinalityMetricsRegistry()

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace = TraceContext.parse_or_create(request.headers.get("traceparent"))
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["traceparent"] = trace.to_header()
        metrics.inc(
            "fow_http_requests_total",
            {"service": "api", "status_class": f"{response.status_code // 100}xx"},
        )
        return response

    @app.exception_handler(AuthError)
    async def auth_error_handler(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @app.exception_handler(AuthorizationError)
    async def authz_error_handler(_: Request, exc: AuthorizationError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(DualControlViolationError)
    async def dual_control_handler(_: Request, exc: DualControlViolationError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(UnknownActionTypeError)
    async def unknown_action_handler(_: Request, exc: UnknownActionTypeError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(ActionConflictError)
    @app.exception_handler(ActionStateError)
    async def action_conflict_handler(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    def get_current_principal(
        authorization: Annotated[str | None, Header()] = None,
    ) -> Principal:
        if not authorization or not authorization.startswith("Bearer "):
            emit_security_event(
                "auth.missing_bearer",
                status_code=401,
                permission=None,
                outcome="denied",
                reason="missing_bearer_header",
            )
            raise AuthError("Missing or malformed Authorization header.")
        token = authorization.removeprefix("Bearer ").strip()
        try:
            return oidc_verifier.verify_token(token)
        except AuthError:
            emit_security_event(
                "auth.invalid_token",
                status_code=401,
                permission=None,
                outcome="denied",
                reason="invalid_oidc_jwt",
            )
            raise

    def require_permission(permission: str) -> Callable[[Principal], Principal]:
        def _dependency(
            principal: Annotated[Principal, Depends(get_current_principal)],
        ) -> Principal:
            rbac_guard.authorize(principal, permission)
            return principal

        return _dependency

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/metrics", response_class=PlainTextResponse)
    async def prometheus_metrics() -> PlainTextResponse:
        return PlainTextResponse(
            metrics.render_prometheus(), media_type="text/plain; version=0.0.4"
        )

    @app.get("/api/v1/auth/whoami")
    async def whoami(
        principal: Annotated[Principal, Depends(get_current_principal)],
    ) -> dict[str, object]:
        return {
            "sub": principal.sub,
            "tenant_id": str(principal.tenant_id),
            "roles": sorted(principal.roles),
        }

    @app.get("/api/v1/cases")
    async def list_cases(
        principal: Annotated[Principal, Depends(require_permission("cases:read"))],
        x_tenant_id: Annotated[str | None, Header()] = None,
    ) -> dict[str, object]:
        if x_tenant_id is not None:
            try:
                target_tid = UUID(x_tenant_id)
            except ValueError as exc:
                raise AuthorizationError("Invalid X-Tenant-Id header.") from exc
            rbac_guard.authorize(principal, "cases:read", target_tenant_id=target_tid)

        cases = await case_repo.list_cases(principal.tenant_id)
        return {
            "items": [
                {
                    "id": str(c.id),
                    "tenant_id": str(c.tenant_id),
                    "external_ref": c.external_ref,
                    "case_type": c.case_type,
                    "status": c.status,
                    "financial_impact": str(c.financial_impact),
                    "currency": c.currency,
                    "sla_due_at": c.sla_due_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    "version": c.version,
                }
                for c in cases
            ]
        }

    if action_engine is not None:
        engine = action_engine

        @app.post("/api/v1/actions", status_code=201)
        async def propose_action(
            body: ProposeActionRequest,
            principal: Annotated[Principal, Depends(require_permission("actions:propose"))],
        ) -> dict[str, object]:
            action = await engine.propose_action(principal, **body.model_dump())
            return {"action": _serialize_action(action)}

        @app.post("/api/v1/actions/{action_id}/approve")
        async def approve_action(
            action_id: UUID,
            body: ApproveActionRequest,
            principal: Annotated[Principal, Depends(get_current_principal)],
        ) -> dict[str, object]:
            action, outbox = await engine.approve_action(
                principal, action_id=action_id, expected_version=body.expected_version
            )
            return {
                "action": _serialize_action(action),
                "outbox_id": str(outbox.id) if outbox else None,
            }

        @app.post("/api/v1/actions/{action_id}/reject")
        async def reject_action(
            action_id: UUID,
            body: RejectActionRequest,
            principal: Annotated[Principal, Depends(require_permission("actions:reject"))],
        ) -> dict[str, object]:
            action = await engine.reject_action(principal, action_id=action_id, **body.model_dump())
            return {"action": _serialize_action(action)}

        @app.get("/api/v1/audit/verify")
        async def verify_audit(
            principal: Annotated[Principal, Depends(require_permission("audit:verify"))],
        ) -> dict[str, object]:
            valid, detail = await engine.verify_tenant_audit_chain(principal)
            return {"valid": valid, "detail": detail}

    return app
