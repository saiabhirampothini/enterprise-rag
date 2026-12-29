"""Verify tenant JWTs signed by a trusted issuer with HS256."""

import base64
import binascii
import hashlib
import hmac
import json
import time
from uuid import UUID

from enterprise_rag.application.retrieval import (
    TenantAuthenticationError,
    TenantAuthenticationUnavailable,
)
from enterprise_rag.domain.retrieval import TenantContext


def _decode(segment: str) -> bytes:
    return base64.b64decode(segment + "=" * (-len(segment) % 4), altchars=b"-_", validate=True)


class SignedTenantTokenResolver:
    def __init__(self, secret: str | None, issuer: str, audience: str) -> None:
        if secret is not None and len(secret.encode()) < 32:
            raise ValueError("Tenant token signing secret must contain at least 32 bytes")
        self._secret = secret.encode() if secret else None
        self._issuer = issuer
        self._audience = audience

    def resolve(self, credential: str | None, tenant_id: UUID | None = None) -> TenantContext:
        if tenant_id is not None:
            raise TenantAuthenticationError()
        if self._secret is None:
            raise TenantAuthenticationUnavailable()
        try:
            if not credential or len(credential) > 8192:
                raise ValueError
            scheme, token = credential.split(" ", 1)
            if scheme.lower() != "bearer":
                raise ValueError
            header, payload, signature = token.split(".")
            expected = hmac.new(
                self._secret, f"{header}.{payload}".encode(), hashlib.sha256
            ).digest()
            if not hmac.compare_digest(expected, _decode(signature)):
                raise ValueError
            metadata = json.loads(_decode(header))
            claims = json.loads(_decode(payload))
            if not isinstance(metadata, dict) or metadata.get("alg") != "HS256":
                raise ValueError
            if not isinstance(claims, dict):
                raise ValueError
            now = time.time()
            if (
                claims.get("iss") != self._issuer
                or claims.get("aud") != self._audience
                or type(claims.get("exp")) is not int
                or claims["exp"] <= now
                or ("nbf" in claims and (type(claims["nbf"]) is not int or claims["nbf"] > now))
            ):
                raise ValueError
            return TenantContext(UUID(claims["tenant_id"]))
        except (
            ValueError,
            TypeError,
            KeyError,
            UnicodeError,
            binascii.Error,
            AttributeError,
        ) as exc:
            raise TenantAuthenticationError() from exc


class LocalTenantHeaderResolver:
    """Trust the tenant header for local development only."""

    def resolve(self, credential: str | None, tenant_id: UUID | None = None) -> TenantContext:
        if tenant_id is None:
            raise TenantAuthenticationError()
        return TenantContext(tenant_id)
