from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import get_settings


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    """Hash a plaintext password using scrypt with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${_b64url_encode(salt)}${_b64url_encode(derived)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        scheme, salt_b64, hash_b64 = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = _b64url_decode(salt_b64)
        expected = _b64url_decode(hash_b64)
    except Exception:
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def hash_token(raw_token: str) -> str:
    """Hash an opaque token (e.g. refresh token) with SHA-256 for storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    subject: str,
    role: str,
    extra_claims: dict[str, Any] | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed HS256 JWT access token."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))

    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "type": "access",
    }
    if extra_claims:
        payload.update(extra_claims)

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    sig = hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate an HS256 JWT access token. Raises ValueError on failure."""
    settings = get_settings()
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token format")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed token header") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise ValueError("Unsupported or invalid token algorithm/type")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()

    try:
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise ValueError("Invalid token signature")
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Malformed token payload") from exc

    if not isinstance(payload, dict):
        raise ValueError("Malformed token payload")

    now_ts = datetime.now(timezone.utc).timestamp()
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or now_ts >= exp:
        raise ValueError("Token has expired")

    iat = payload.get("iat")
    if isinstance(iat, bool) or not isinstance(iat, (int, float)) or iat > now_ts + 60:
        raise ValueError("Invalid token issued-at claim")

    nbf = payload.get("nbf")
    if nbf is not None and (isinstance(nbf, bool) or not isinstance(nbf, (int, float)) or nbf > now_ts + 60):
        raise ValueError("Token is not yet valid")

    if payload.get("type") != "access":
        raise ValueError("Invalid token type")

    return payload


def sign_n8n_payload(raw_body: bytes, secret: str, timestamp: str) -> str:
    """Compute HMAC-SHA256 hex signature over canonical `<timestamp>.<raw_body>`."""
    canonical = f"{timestamp}.".encode("utf-8") + raw_body
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_n8n_signature(
    raw_body: bytes,
    provided_signature: str | None,
    secret: str,
    timestamp: str | None,
) -> bool:
    """Verify an HMAC-SHA256 signature sent by n8n over `<timestamp>.<raw_body>`."""
    if not provided_signature or not timestamp:
        return False
    expected = sign_n8n_payload(raw_body, secret, timestamp)
    return hmac.compare_digest(expected, provided_signature.strip())


MAX_RETRIEVAL_RECEIPT_CHARS = 16384
MAX_RETRIEVAL_RECEIPT_HITS = 20


def sign_retrieval_receipt(payload: dict[str, Any], secret: str) -> str:
    """Sign a canonical JSON retrieval receipt payload with HMAC-SHA256."""
    canonical_bytes = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    payload_b64 = _b64url_encode(canonical_bytes)
    sig = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_retrieval_receipt(
    receipt: str,
    secret: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify an HMAC-SHA256 signed retrieval receipt and validate timestamps and structure."""
    if not isinstance(receipt, str) or len(receipt) > MAX_RETRIEVAL_RECEIPT_CHARS:
        raise ValueError("Retrieval receipt exceeds maximum allowed length")

    parts = receipt.strip().split(".")
    if len(parts) != 2:
        raise ValueError("Invalid retrieval receipt format")

    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    try:
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            raise ValueError("Invalid retrieval receipt signature")
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Malformed retrieval receipt payload") from exc

    if not isinstance(payload, dict):
        raise ValueError("Malformed retrieval receipt payload")

    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or now_ts >= exp:
        raise ValueError("Retrieval receipt has expired")

    iat = payload.get("iat")
    if isinstance(iat, bool) or not isinstance(iat, (int, float)) or iat > now_ts + 60:
        raise ValueError("Invalid retrieval receipt issued-at claim")

    hits = payload.get("hits")
    if not isinstance(hits, list) or len(hits) > MAX_RETRIEVAL_RECEIPT_HITS:
        raise ValueError("Invalid retrieval receipt hits structure or count")
    for item in hits:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("chunk_id"), str)
            or not item["chunk_id"].strip()
            or not isinstance(item.get("document_id"), str)
            or not item["document_id"].strip()
        ):
            raise ValueError("Invalid retrieval receipt hit entry")

    return payload
