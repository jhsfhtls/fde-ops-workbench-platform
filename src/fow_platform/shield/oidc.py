"""OIDC/JWT RS256 verification and fail-closed local demo issuer (POP_T_139)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm


class AuthError(Exception):
    """Raised when JWT/OIDC authentication fails."""


@dataclass(frozen=True)
class Principal:
    """Authenticated caller identity bound to a single tenant and role set."""

    sub: str
    tenant_id: UUID
    roles: frozenset[str]


@dataclass(frozen=True)
class OidcSettings:
    """Configuration for OIDC RS256 verification."""

    issuer: str
    audience: str
    app_env: str = "production"
    jwks_url: str | None = None
    static_jwks: dict[str, Any] | None = None
    jwks_ttl_seconds: int = 300


class OidcVerifier:
    """Verifies RS256 OIDC JWTs against static or remote JWKS with strict claim checks."""

    def __init__(self, settings: OidcSettings) -> None:
        if settings.static_jwks is None and not settings.jwks_url:
            raise ValueError("Either static_jwks or jwks_url must be configured.")
        self._settings = settings
        self._cached_jwks: dict[str, Any] | None = settings.static_jwks
        self._cache_expires_at = float("inf") if settings.static_jwks is not None else 0.0

    def _get_jwks(self, force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force_refresh and self._cached_jwks is not None and now < self._cache_expires_at:
            return self._cached_jwks
        if self._settings.static_jwks is not None:
            return self._settings.static_jwks
        if not self._settings.jwks_url:
            raise AuthError("JWKS URL is not configured.")
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.get(self._settings.jwks_url)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthError("Unable to retrieve OIDC JWKS.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
            raise AuthError("Invalid JWKS payload.")
        self._cached_jwks = payload
        self._cache_expires_at = now + self._settings.jwks_ttl_seconds
        return payload

    def _resolve_signing_key(self, token: str) -> Any:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError("Malformed JWT header.") from exc

        if header.get("alg") != "RS256":
            raise AuthError("Only RS256 JWT signatures are accepted.")

        kid = header.get("kid")
        if not isinstance(kid, str) or not kid.strip():
            raise AuthError("JWT header missing 'kid'.")

        jwks = self._get_jwks()
        match = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
        if match is None and self._settings.jwks_url:
            jwks = self._get_jwks(force_refresh=True)
            match = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
        if match is None:
            raise AuthError("Unknown JWT signing key id.")

        try:
            return RSAAlgorithm.from_jwk(match)
        except Exception as exc:
            raise AuthError("Invalid JWK signing key.") from exc

    def verify_token(self, token: str) -> Principal:
        """Verify token signature, standard OIDC claims, tenant_id UUID, and roles."""
        if not token or not token.strip():
            raise AuthError("Missing bearer token.")

        key = self._resolve_signing_key(token)
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["RS256"],
                audience=self._settings.audience,
                issuer=self._settings.issuer,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"Token validation failed: {exc}") from exc

        sub = claims.get("sub")
        raw_tenant = claims.get("tenant_id")
        raw_roles = claims.get("roles")

        if not isinstance(sub, str) or not sub.strip():
            raise AuthError("Token missing valid 'sub' claim.")
        if not isinstance(raw_tenant, str):
            raise AuthError("Token missing 'tenant_id' claim.")
        try:
            tenant_id = UUID(raw_tenant)
        except ValueError as exc:
            raise AuthError("Token 'tenant_id' is not a valid UUID.") from exc

        if (
            not isinstance(raw_roles, list)
            or not raw_roles
            or not all(isinstance(r, str) and r.strip() for r in raw_roles)
        ):
            raise AuthError("Token missing non-empty 'roles' claim.")

        return Principal(sub=sub.strip(), tenant_id=tenant_id, roles=frozenset(raw_roles))


class LocalDemoOidcIssuer:
    """Ephemeral RS256 JWT issuer strictly restricted to APP_ENV=local_demo."""

    def __init__(self, issuer: str, audience: str, app_env: str, kid: str = "demo-key-1") -> None:
        if app_env != "local_demo":
            raise RuntimeError("LocalDemoOidcIssuer is only permitted when APP_ENV=local_demo.")
        self._issuer = issuer
        self._audience = audience
        self._kid = kid
        self._private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwks(self) -> dict[str, Any]:
        """Export public JWKS dictionary for OidcVerifier."""
        jwk = RSAAlgorithm.to_jwk(self._private_key.public_key(), as_dict=True)
        jwk["kid"] = self._kid
        jwk["use"] = "sig"
        jwk["alg"] = "RS256"
        return {"keys": [jwk]}

    def issue_token(
        self,
        *,
        sub: str,
        tenant_id: UUID | str,
        roles: Sequence[str],
        expires_in_seconds: int = 900,
        issuer_override: str | None = None,
        audience_override: str | None = None,
    ) -> str:
        """Issue a signed RS256 JWT for local demo or tests."""
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": issuer_override or self._issuer,
            "aud": audience_override or self._audience,
            "sub": sub,
            "tenant_id": str(tenant_id),
            "roles": list(roles),
            "iat": now,
            "nbf": now,
            "exp": now + expires_in_seconds,
        }
        return jwt.encode(
            payload,
            self._private_key,
            algorithm="RS256",
            headers={"kid": self._kid},
        )
