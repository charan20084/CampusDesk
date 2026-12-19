from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import Base
from app.core.exceptions import UnauthorizedError
from app.core.rate_limit import InMemoryRateLimiter, RateLimitExceededError, rate_limiter
from app.core.security import create_access_token, hash_password, sign_n8n_payload
from app.modules.auth.models import User, UserRole
from app.modules.auth.service import AuthService
from tests.conftest import auth_header


@pytest.fixture(autouse=True)
def _clear_rate_limiter() -> None:
    rate_limiter.reset()


def _b64url(obj: dict) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def test_wrong_credentials_and_password_policy(client: TestClient) -> None:
    r_weak = client.post(
        "/api/v1/auth/register",
        json={
            "email": "weak@campus.edu",
            "full_name": "Weak User",
            "password": "password123",
            "role": "STUDENT",
        },
    )
    assert r_weak.status_code == 422

    r_ok = client.post(
        "/api/v1/auth/register",
        json={
            "email": "valid@campus.edu",
            "full_name": "Valid User",
            "password": "ValidPass123!",
            "role": "STUDENT",
        },
    )
    assert r_ok.status_code == 201

    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "valid@campus.edu", "password": "WrongPass123!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@campus.edu", "password": "ValidPass123!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "valid@campus.edu", "password": "A" * 200},
        ).status_code
        == 422
    )


def test_expired_tampered_nbf_bool_and_wrong_type_jwts(client: TestClient, admin_user: User) -> None:
    expired = create_access_token(
        subject=admin_user.id,
        role=admin_user.role.value,
        expires_delta=timedelta(seconds=-10),
    )
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    valid = create_access_token(subject=admin_user.id, role=admin_user.role.value)
    h, p, s = valid.split(".")
    tampered = f"{h}.{p}.{'A' * len(s)}"
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {tampered}"}).status_code == 401

    none_token = f"{_b64url({'alg': 'none', 'typ': 'JWT'})}.{_b64url({'sub': admin_user.id, 'type': 'access', 'exp': 9999999999, 'iat': 1})}.sig"
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {none_token}"}).status_code == 401

    wrong_type = create_access_token(
        subject=admin_user.id,
        role=admin_user.role.value,
        extra_claims={"type": "refresh"},
    )
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {wrong_type}"}).status_code == 401

    future_nbf = create_access_token(
        subject=admin_user.id,
        role=admin_user.role.value,
        extra_claims={"nbf": int(time.time()) + 3600},
    )
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {future_nbf}"}).status_code == 401

    bool_exp = create_access_token(
        subject=admin_user.id,
        role=admin_user.role.value,
        extra_claims={"exp": True},
    )
    assert client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {bool_exp}"}).status_code == 401


def test_refresh_rotation_family_isolation_and_logout(client: TestClient, admin_user: User) -> None:
    # Device 1 logs in (family 1)
    rt_dev1 = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@campus.edu", "password": "AdminPass123!"},
    ).json()["refresh_token"]

    # Device 2 logs in independently (family 2)
    rt_dev2 = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@campus.edu", "password": "AdminPass123!"},
    ).json()["refresh_token"]

    # Rotate device 1: rt_dev1 -> rt_dev1_next
    rot = client.post("/api/v1/auth/refresh", json={"refresh_token": rt_dev1})
    assert rot.status_code == 200
    rt_dev1_next = rot.json()["refresh_token"]
    assert rt_dev1_next != rt_dev1

    # Replay old rt_dev1 -> 401 and revokes family 1 (rt_dev1_next)
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": rt_dev1}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": rt_dev1_next}).status_code == 401

    # Device 2's independent session remains valid!
    rot_dev2 = client.post("/api/v1/auth/refresh", json={"refresh_token": rt_dev2})
    assert rot_dev2.status_code == 200
    rt_dev2_next = rot_dev2.json()["refresh_token"]

    # Logout revokes device 2's active token
    assert client.post("/api/v1/auth/logout", json={"refresh_token": rt_dev2_next}).status_code == 204
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": rt_dev2_next}).status_code == 401


def test_concurrent_refresh_preserves_winner_token(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent_refresh.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)

    with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as setup_db:
        user = User(
            email="concurrent@campus.edu",
            full_name="Concurrent User",
            password_hash=hash_password("Password123!"),
            role=UserRole.ADMIN,
            is_active=True,
        )
        setup_db.add(user)
        setup_db.commit()
        rt = AuthService(setup_db).authenticate("concurrent@campus.edu", "Password123!").refresh_token

    barrier = threading.Barrier(2)

    def _attempt() -> tuple[str, str | None]:
        with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as thread_db:
            svc = AuthService(thread_db)
            orig_get = svc.tokens.get_by_hash

            def _synced_get(token_hash: str):
                rec = orig_get(token_hash)
                barrier.wait(timeout=5)
                return rec

            svc.tokens.get_by_hash = _synced_get  # type: ignore[method-assign]
            try:
                res = svc.refresh(rt)
                return ("ok", res.refresh_token)
            except UnauthorizedError:
                return ("rejected", None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: _attempt(), range(2)))

    statuses = sorted(status for status, _ in outcomes)
    assert statuses == ["ok", "rejected"]

    winning_token = next(tok for status, tok in outcomes if status == "ok")
    assert winning_token is not None

    # Critical assertion: the winning request's replacement token MUST remain usable!
    with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as verify_db:
        follow_up = AuthService(verify_db).refresh(winning_token)
        assert follow_up.refresh_token != winning_token

    eng.dispose()


def test_failed_replacement_insert_rolls_back_revocation(
    client: TestClient, db_session: Session, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@campus.edu", "password": "AdminPass123!"},
    ).json()["refresh_token"]

    svc = AuthService(db_session)

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("Simulated DB insert failure")

    monkeypatch.setattr(svc.tokens.db, "add", _boom)
    with pytest.raises(RuntimeError, match="Simulated DB insert failure"):
        svc.refresh(rt)

    # Because rotate_token rolled back cleanly, rt must still be usable
    monkeypatch.undo()
    ok = client.post("/api/v1/auth/refresh", json={"refresh_token": rt})
    assert ok.status_code == 200


def test_account_deactivation_revokes_tokens(client: TestClient, admin_user: User) -> None:
    stu = client.post(
        "/api/v1/auth/register",
        json={
            "email": "deact@campus.edu",
            "full_name": "Deact Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    ).json()
    tokens = client.post(
        "/api/v1/auth/login",
        json={"email": "deact@campus.edu", "password": "Password123!"},
    ).json()

    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
    assert (
        client.patch(
            f"/api/v1/users/{stu['id']}/status",
            json={"is_active": False},
            headers=admin_hdr,
        ).status_code
        == 200
    )

    assert (
        client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}).status_code
        == 403
    )
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_privilege_escalation_and_cross_department_access(client: TestClient, admin_user: User) -> None:
    assert client.get("/api/v1/departments").status_code == 401
    assert client.get("/api/v1/categories").status_code == 401

    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": "s@campus.edu", "full_name": "Staff Candidate", "password": "Password123!", "role": "STAFF"},
        ).status_code
        == 403
    )
    client.post(
        "/api/v1/auth/register",
        json={"email": "stu_esc@campus.edu", "full_name": "Stu Esc", "password": "Password123!", "role": "STUDENT"},
    )
    stu_hdr = auth_header(client, "stu_esc@campus.edu", "Password123!")
    assert client.get("/api/v1/users", headers=stu_hdr).status_code == 403
    assert (
        client.post(
            "/api/v1/users",
            json={"email": "x@campus.edu", "full_name": "X", "password": "Password123!", "role": "ADMIN"},
            headers=stu_hdr,
        ).status_code
        == 403
    )

    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
    d1 = client.post("/api/v1/departments", json={"code": "D1", "name": "Dept 1"}, headers=admin_hdr).json()
    d2 = client.post("/api/v1/departments", json={"code": "D2", "name": "Dept 2"}, headers=admin_hdr).json()
    s1 = client.post(
        "/api/v1/users",
        json={"email": "s1_d1@campus.edu", "full_name": "S1", "password": "Password123!", "role": "STAFF"},
        headers=admin_hdr,
    ).json()
    client.post(
        "/api/v1/staff/assignments",
        json={"user_id": s1["id"], "department_id": d1["id"]},
        headers=admin_hdr,
    )
    s1_hdr = auth_header(client, "s1_d1@campus.edu", "Password123!")
    assert client.get(f"/api/v1/departments/{d1['id']}/staff", headers=s1_hdr).status_code == 200
    assert client.get(f"/api/v1/departments/{d2['id']}/staff", headers=s1_hdr).status_code == 403


def test_n8n_timestamp_replay_and_hmac_verification(client: TestClient) -> None:
    settings = get_settings()
    payload = {
        "message_id": "msg-1",
        "workflow_execution_id": "exec-1",
        "processing_status": "COMPLETED",
        "assistant_reply": "hi",
    }
    raw = json.dumps(payload).encode("utf-8")

    # Missing timestamp -> 401
    assert (
        client.post(
            "/api/v1/internal/conversations/conv-1/ai-callback",
            content=raw,
            headers={"X-Service-Token": settings.n8n_service_token, "Content-Type": "application/json"},
        ).status_code
        == 401
    )

    # Expired timestamp -> 401 (even with valid signature for that old timestamp)
    old_ts = str(int(time.time()) - 600)
    old_sig = sign_n8n_payload(raw, settings.n8n_webhook_secret, timestamp=old_ts)
    assert (
        client.post(
            "/api/v1/internal/conversations/conv-1/ai-callback",
            content=raw,
            headers={
                "X-Service-Token": settings.n8n_service_token,
                "X-CampusDesk-Timestamp": old_ts,
                "X-CampusDesk-Signature": old_sig,
                "Content-Type": "application/json",
            },
        ).status_code
        == 401
    )

    # Tampered timestamp -> 401
    fresh_ts = str(int(time.time()))
    sig_for_old = sign_n8n_payload(raw, settings.n8n_webhook_secret, timestamp=old_ts)
    assert (
        client.post(
            "/api/v1/internal/conversations/conv-1/ai-callback",
            content=raw,
            headers={
                "X-Service-Token": settings.n8n_service_token,
                "X-CampusDesk-Timestamp": fresh_ts,
                "X-CampusDesk-Signature": sig_for_old,
                "Content-Type": "application/json",
            },
        ).status_code
        == 401
    )

    # GET endpoint still works with X-Service-Token alone
    assert (
        client.get(
            "/api/v1/internal/reports/daily-unresolved",
            headers={"X-Service-Token": settings.n8n_service_token},
        ).status_code
        == 200
    )


def test_rate_limiter_enforces_429_and_bounds_memory(client: TestClient) -> None:
    for _ in range(20):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@campus.edu", "password": "WrongPassword1!"},
        )
        assert resp.status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@campus.edu", "password": "WrongPassword1!"},
        ).status_code
        == 429
    )

    # Bounded bucket count under unique-IP flood
    limiter = InMemoryRateLimiter(max_buckets=5)
    for i in range(20):
        limiter.check(f"ip-{i}", max_requests=5, window_seconds=60)
    assert limiter.bucket_count() <= 5

    with pytest.raises(RateLimitExceededError):
        for _ in range(6):
            limiter.check("flood-ip", max_requests=5, window_seconds=60)


def test_production_startup_rejects_insecure_defaults() -> None:
    base_prod = dict(
        app_env="production",
        debug=False,
        database_url="postgresql+psycopg2://campus_prod:Str0ngDbPass!@db.campus.internal:5432/campusdesk",
        jwt_secret_key="a-very-long-random-production-secret-key-at-least-32-chars",
        n8n_service_token="prod-n8n-service-token-strong",
        n8n_webhook_secret="prod-n8n-webhook-secret-strong",
    )
    Settings(**base_prod).validate_production_secrets()

    with pytest.raises(RuntimeError, match="DEBUG"):
        Settings(**{**base_prod, "debug": True}).validate_production_secrets()

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        Settings(**{**base_prod, "database_url": "postgresql+psycopg2://postgres:postgres@localhost:5432/campusdesk"}).validate_production_secrets()

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        Settings(**{**base_prod, "jwt_secret_key": "dev-insecure-secret-change-me"}).validate_production_secrets()

    with pytest.raises(RuntimeError, match="N8N_SERVICE_TOKEN"):
        Settings(**{**base_prod, "n8n_service_token": "dev-n8n-service-token"}).validate_production_secrets()

    with pytest.raises(RuntimeError, match="N8N_WEBHOOK_SECRET"):
        Settings(**{**base_prod, "n8n_webhook_secret": "dev-n8n-webhook-secret"}).validate_production_secrets()
