"""Single-owner bearer credentials shared by setup and the application's ingress."""

from hmac import compare_digest
import re


class Access:
    def __init__(self, env):
        self.keys = {
            role: env.get(role.upper() + "_TOKEN", "")
            for role in ("admin", "operator", "viewer")
        }
        if any(
            not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", key)
            for key in self.keys.values()
        ):
            raise ValueError(
                "Generate three role tokens using scripts/setup (32+ URL-safe characters each)"
            )
        if len(set(self.keys.values())) != 3:
            raise ValueError("Role tokens must be distinct")

    def identify(self, header):
        prefix, _, key = header.partition(" ")
        if prefix.lower() == "bearer" and key.isascii() and len(key) <= 256:
            for role, configured in self.keys.items():
                if compare_digest(key, configured):
                    return role
        return None
