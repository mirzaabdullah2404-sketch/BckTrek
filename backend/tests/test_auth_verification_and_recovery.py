"""Unit and integration tests for email verification and password recovery flows."""

import os
from urllib.parse import parse_qs, urlsplit
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.core.database import Base, get_session_factory, set_tenant_context
from app.core.mailer import build_frontend_link, send_transactional_email
import app.core.models  # noqa: F401
from app.main import app
from app.modules.auth.models import AuthActionToken
from app.modules.auth.schemas import (
    ForgotPasswordRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
)


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run auth recovery tests.")


def _cleanup_tenants(tenant_ids: list[str]) -> None:
    admin_url = get_settings().MIGRATION_DATABASE_URL
    if not tenant_ids or not admin_url:
        return
    engine = create_engine(admin_url)
    try:
        with engine.begin() as conn:
            for tid in tenant_ids:
                conn.execute(
                    text("DELETE FROM public.auth_action_tokens WHERE tenant_id = CAST(:tid AS uuid)"),
                    {"tid": tid},
                )
                conn.execute(
                    text("DELETE FROM public.users WHERE tenant_id = CAST(:tid AS uuid)"),
                    {"tid": tid},
                )
                conn.execute(
                    text("DELETE FROM public.tenants WHERE id = CAST(:tid AS uuid)"),
                    {"tid": tid},
                )
    finally:
        engine.dispose()


def _extract_token(url: str) -> str:
    parsed = urlsplit(url)
    tokens = parse_qs(parsed.query).get("token", [])
    assert len(tokens) == 1
    return tokens[0]


def test_auth_action_schemas_and_table_registered() -> None:
    assert "auth_action_tokens" in Base.metadata.tables

    req = VerifyEmailRequest(token="  abc123def456ghi789  ")
    assert req.token == "abc123def456ghi789"

    with pytest.raises(ValueError):
        VerifyEmailRequest(token="too-short")
    with pytest.raises(ValueError):
        VerifyEmailRequest(token="abc123def456\nghi789")

    forgot = ForgotPasswordRequest(email="  Owner@Example.COM ")
    assert forgot.email == "owner@example.com"
    resend = ResendVerificationRequest(email="OWNER@EXAMPLE.COM")
    assert resend.email == "owner@example.com"

    with pytest.raises(ValueError):
        ResetPasswordRequest(token="abc123def456ghi789", new_password="short")
    with pytest.raises(ValueError):
        ResetPasswordRequest(token="abc123def456ghi789", new_password="é" * 40)


def test_mailer_link_builder_and_smtp_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    base_settings = get_settings()

    monkeypatch.setattr(
        "app.core.mailer.get_settings",
        lambda: base_settings.model_copy(
            update={"FRONTEND_BASE_URL": "https://app.example.com/", "SMTP_HOST": None}
        ),
    )
    link = build_frontend_link("/verify-email", "tok+value/with=chars")
    assert link == "https://app.example.com/verify-email?token=tok%2Bvalue%2Fwith%3Dchars"
    assert (
        send_transactional_email(
            to_email="owner@example.com",
            subject="Test",
            text_body="hello",
        )
        is False
    )

    sent_messages = []

    class _FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int = 10) -> None:
            self.host = host
            self.port = port
            self.started_tls = False
            self.logged_in = None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def starttls(self) -> None:
            self.started_tls = True

        def login(self, user: str, password: str) -> None:
            self.logged_in = (user, password)

        def send_message(self, msg) -> None:
            sent_messages.append((msg, self.started_tls, self.logged_in))

    monkeypatch.setattr(
        "app.core.mailer.get_settings",
        lambda: base_settings.model_copy(
            update={
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": 587,
                "SMTP_USERNAME": "mailer",
                "SMTP_PASSWORD": "secret",
                "SMTP_FROM_EMAIL": "noreply@example.com",
                "SMTP_USE_TLS": True,
                "SMTP_USE_SSL": False,
            }
        ),
    )
    monkeypatch.setattr("app.core.mailer.smtplib.SMTP", _FakeSMTP)

    assert (
        send_transactional_email(
            to_email="owner@example.com\r\nBcc: evil@attacker.com",
            subject="Verify\nInjected",
            text_body="Body",
            html_body="<p>Body</p>",
        )
        is True
    )
    assert len(sent_messages) == 1
    msg, started_tls, creds = sent_messages[0]
    assert started_tls is True
    assert creds == ("mailer", "secret")
    assert "\n" not in msg["To"] and "\r" not in msg["To"]
    assert "\n" not in msg["Subject"] and "\r" not in msg["Subject"]


def test_email_verification_and_password_recovery_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_live_postgres()

    sent_verifications: list[tuple[str, str]] = []
    sent_resets: list[tuple[str, str]] = []

    monkeypatch.setattr(
        "app.modules.auth.service.send_verification_email",
        lambda email, url: sent_verifications.append((email, url)) or True,
    )
    monkeypatch.setattr(
        "app.modules.auth.service.send_password_reset_email",
        lambda email, url: sent_resets.append((email, url)) or True,
    )

    client = TestClient(app)
    suffix = uuid.uuid4().hex[:10]
    email_a = f"verify-owner-{suffix}@example.com"
    email_b = f"other-owner-{suffix}@example.com"
    created_tenant_ids: list[str] = []

    try:
        # 1. Register sends initial verification email and sets email_verified=False
        reg_a = client.post(
            "/api/v1/auth/register",
            json={
                "business_name": f"Verify Test {suffix}",
                "email": email_a,
                "password": "OldPassword123!",
                "currency": "PKR",
                "timezone": "Asia/Karachi",
            },
        )
        assert reg_a.status_code == 201, reg_a.text
        body_a = reg_a.json()
        tenant_a_id = body_a["workspace"]["id"]
        created_tenant_ids.append(tenant_a_id)
        assert body_a["user"]["email_verified"] is False
        assert body_a["user"]["email_verified_at"] is None
        assert len(sent_verifications) == 1
        token_v1 = _extract_token(sent_verifications[0][1])

        # Register a second workspace B for RLS isolation test later
        reg_b = client.post(
            "/api/v1/auth/register",
            json={
                "business_name": f"Other Test {suffix}",
                "email": email_b,
                "password": "OtherPassword123!",
                "currency": "PKR",
                "timezone": "Asia/Karachi",
            },
        )
        assert reg_b.status_code == 201, reg_b.text
        tenant_b_id = reg_b.json()["workspace"]["id"]
        created_tenant_ids.append(tenant_b_id)

        # 2. Bogus verification token fails cleanly
        bad_verify = client.post(
            "/api/v1/auth/verify-email",
            json={"token": "nonexistent_token_1234567890"},
        )
        assert bad_verify.status_code == 400

        # 3. Resend for unknown email succeeds generically without sending mail
        before_count = len(sent_verifications)
        unknown_resend = client.post(
            "/api/v1/auth/resend-verification",
            json={"email": f"missing-{suffix}@example.com"},
        )
        assert unknown_resend.status_code == 200
        assert len(sent_verifications) == before_count

        # 4. Resend for A sends token_v2 and invalidates token_v1
        resend_a = client.post(
            "/api/v1/auth/resend-verification",
            json={"email": email_a},
        )
        assert resend_a.status_code == 200
        assert len(sent_verifications) == before_count + 1
        token_v2 = _extract_token(sent_verifications[-1][1])
        assert token_v2 != token_v1

        stale_verify = client.post("/api/v1/auth/verify-email", json={"token": token_v1})
        assert stale_verify.status_code == 400

        # 5. Valid token_v2 verifies email and blocks replay
        ok_verify = client.post("/api/v1/auth/verify-email", json={"token": token_v2})
        assert ok_verify.status_code == 200, ok_verify.text
        assert ok_verify.json()["email_verified"] is True
        assert ok_verify.json()["email_verified_at"] is not None

        replay_verify = client.post("/api/v1/auth/verify-email", json={"token": token_v2})
        assert replay_verify.status_code == 400

        # 6. /me and fresh /login reflect verified state
        me_resp = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {body_a['access_token']}"},
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["user"]["email_verified"] is True
        assert me_resp.json()["user"]["email_verified_at"] is not None

        login_ok = client.post(
            "/api/v1/auth/login",
            json={"email": email_a, "password": "OldPassword123!"},
        )
        assert login_ok.status_code == 200
        assert login_ok.json()["user"]["email_verified"] is True

        # Resending after verified is a no-op (no duplicate email sent)
        before_verified_resend = len(sent_verifications)
        already_verified_resend = client.post(
            "/api/v1/auth/resend-verification",
            json={"email": email_a},
        )
        assert already_verified_resend.status_code == 200
        assert len(sent_verifications) == before_verified_resend

        # 7. RLS check on auth_action_tokens: Tenant B cannot see Tenant A's tokens
        session_factory = get_session_factory()
        with session_factory() as db:
            # No tenant context set -> 0 rows
            assert db.query(AuthActionToken).all() == []
        with session_factory() as db:
            set_tenant_context(db, uuid.UUID(tenant_b_id))
            b_tokens = db.query(AuthActionToken).all()
            assert all(str(t.tenant_id) == tenant_b_id for t in b_tokens)

        # 8. Password recovery: unknown email returns 200 without sending email
        unknown_forgot = client.post(
            "/api/v1/auth/forgot-password",
            json={"email": f"missing-{suffix}@example.com"},
        )
        assert unknown_forgot.status_code == 200
        assert len(sent_resets) == 0

        # 9. Registered email receives reset_t1; second request gives reset_t2 and invalidates reset_t1
        forgot_1 = client.post("/api/v1/auth/forgot-password", json={"email": email_a})
        assert forgot_1.status_code == 200
        assert len(sent_resets) == 1
        reset_t1 = _extract_token(sent_resets[0][1])

        forgot_2 = client.post("/api/v1/auth/forgot-password", json={"email": email_a})
        assert forgot_2.status_code == 200
        assert len(sent_resets) == 2
        reset_t2 = _extract_token(sent_resets[1][1])
        assert reset_t2 != reset_t1

        stale_reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_t1, "new_password": "NewPassword456!"},
        )
        assert stale_reset.status_code == 400

        # 10. Consume reset_t2 updates password and invalidates replay
        ok_reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_t2, "new_password": "NewPassword456!"},
        )
        assert ok_reset.status_code == 200, ok_reset.text

        replay_reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_t2, "new_password": "AnotherPassword789!"},
        )
        assert replay_reset.status_code == 400

        # 11. Old password rejected (401); new password works (200)
        old_login = client.post(
            "/api/v1/auth/login",
            json={"email": email_a, "password": "OldPassword123!"},
        )
        assert old_login.status_code == 401

        new_login = client.post(
            "/api/v1/auth/login",
            json={"email": email_a, "password": "NewPassword456!"},
        )
        assert new_login.status_code == 200, new_login.text
        assert new_login.json()["user"]["email_verified"] is True
    finally:
        _cleanup_tenants(created_tenant_ids)
