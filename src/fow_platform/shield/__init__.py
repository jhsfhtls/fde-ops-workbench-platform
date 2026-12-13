"""Security, authentication, RBAC, and path isolation primitives."""

from fow_platform.shield.oidc import (
    AuthError,
    LocalDemoOidcIssuer,
    OidcSettings,
    OidcVerifier,
    Principal,
)
from fow_platform.shield.path_shield import ClientPathShield, PathShieldError
from fow_platform.shield.rbac import (
    AuthorizationError,
    RbacGuard,
    RbacPolicy,
    emit_security_event,
)

__all__ = [
    "AuthError",
    "AuthorizationError",
    "ClientPathShield",
    "LocalDemoOidcIssuer",
    "OidcSettings",
    "OidcVerifier",
    "PathShieldError",
    "Principal",
    "RbacGuard",
    "RbacPolicy",
    "emit_security_event",
]
