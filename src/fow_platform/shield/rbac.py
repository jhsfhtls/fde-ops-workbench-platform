"""Deny-by-default RBAC policy enforcement and PII-free security logging (POP_T_139)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import yaml

from fow_platform.shield.oidc import Principal
from fow_platform.shield.path_shield import ClientPathShield

security_logger = logging.getLogger("fow.security")


class AuthorizationError(Exception):
    """Raised when an authenticated principal lacks required permission or tenant match."""


def emit_security_event(
    event: str,
    *,
    status_code: int,
    permission: str | None,
    outcome: str,
    reason: str,
) -> None:
    """Emit structured JSON security telemetry strictly without PII or tokens."""
    payload = {
        "event": event,
        "status_code": status_code,
        "permission": permission,
        "outcome": outcome,
        "reason": reason,
    }
    security_logger.warning(json.dumps(payload, separators=(",", ":")))


@dataclass(frozen=True)
class RbacPolicy:
    """Immutable mapping of role names to granted permissions."""

    roles: dict[str, frozenset[str]]

    @classmethod
    def from_yaml(cls, path: Path, base_dir: Path | None = None) -> RbacPolicy:
        """Load RBAC policy matrix from YAML validated through ClientPathShield."""
        resolved_base = (base_dir or path.parent).resolve()
        shield = ClientPathShield(resolved_base)
        safe_path = shield.validate(path.resolve())
        raw = yaml.safe_load(safe_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("roles"), dict) or not raw["roles"]:
            raise ValueError("RBAC policy YAML must contain a non-empty 'roles' mapping.")

        parsed: dict[str, frozenset[str]] = {}
        for role_name, perms in raw["roles"].items():
            if (
                not isinstance(role_name, str)
                or not isinstance(perms, list)
                or not all(isinstance(p, str) and p.strip() for p in perms)
            ):
                raise ValueError(f"Invalid permission list for role '{role_name}'.")
            parsed[role_name] = frozenset(perms)
        return cls(roles=parsed)

    def permissions_for(self, roles: frozenset[str]) -> frozenset[str]:
        """Return union of permissions granted across the principal's roles."""
        granted: set[str] = set()
        for role in roles:
            granted.update(self.roles.get(role, ()))
        return frozenset(granted)


class RbacGuard:
    """Enforces deny-by-default RBAC permissions and tenant boundary checks."""

    def __init__(self, policy: RbacPolicy) -> None:
        self._policy = policy

    def authorize(
        self,
        principal: Principal,
        permission: str,
        *,
        target_tenant_id: UUID | None = None,
    ) -> None:
        """Verify principal possesses permission and matches target_tenant_id when provided."""
        if target_tenant_id is not None and principal.tenant_id != target_tenant_id:
            emit_security_event(
                "rbac.tenant_mismatch",
                status_code=403,
                permission=permission,
                outcome="denied",
                reason="cross_tenant_header_mismatch",
            )
            raise AuthorizationError("Tenant context mismatch.")

        granted = self._policy.permissions_for(principal.roles)
        if permission not in granted:
            emit_security_event(
                "rbac.permission_denied",
                status_code=403,
                permission=permission,
                outcome="denied",
                reason="missing_permission",
            )
            raise AuthorizationError(f"Permission '{permission}' denied.")
