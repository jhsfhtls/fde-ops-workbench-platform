"""FastAPI control plane with OIDC/RBAC guards, OWASP headers, and RLS case reads."""

import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse

from fow_platform.db.session import CaseRepository
from fow_platform.shield.oidc import AuthError, OidcVerifier, Principal
from fow_platform.shield.rbac import AuthorizationError, RbacGuard, emit_security_event


def _build_traceparent(incoming: str | None) -> str:
    if incoming and len(incoming.split("-")) == 4:
        return incoming
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


def create_app(
    oidc_verifier: OidcVerifier,
    rbac_guard: RbacGuard,
    case_repo: CaseRepository,
) -> FastAPI:
    """Create configured FastAPI application."""
    app = FastAPI(title="FDE Ops Workbench Control Plane", version="0.1.0")

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["traceparent"] = _build_traceparent(request.headers.get("traceparent"))
        return response

    @app.exception_handler(AuthError)
    async def auth_error_handler(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @app.exception_handler(AuthorizationError)
    async def authz_error_handler(_: Request, exc: AuthorizationError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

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

    return app
