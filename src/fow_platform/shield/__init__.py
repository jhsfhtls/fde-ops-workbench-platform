"""Security, authentication, RBAC, and path isolation primitives."""

from fow_platform.shield.path_shield import ClientPathShield, PathShieldError

__all__ = ["ClientPathShield", "PathShieldError"]
