"""Add email_verified_at on users, auth_action_tokens table, RLS, and SECURITY DEFINER helpers.

Revision ID: 0008_auth_verify_and_reset
Revises: 0007_automation_tables
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_auth_verify_and_reset"
down_revision: Union[str, Sequence[str], None] = "0007_automation_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "auth_action_tokens",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "purpose IN ('email_verify', 'password_reset')",
            name="ck_auth_action_tokens_purpose_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_auth_action_tokens_token_hash"),
    )
    op.create_index(
        "ix_auth_action_tokens_user_id",
        "auth_action_tokens",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_auth_action_tokens_tenant_id",
        "auth_action_tokens",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_auth_action_tokens_user_purpose",
        "auth_action_tokens",
        ["user_id", "purpose"],
        unique=False,
    )

    op.execute("ALTER TABLE auth_action_tokens ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE auth_action_tokens FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_auth_action_tokens ON auth_action_tokens
            USING (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid))
            WITH CHECK (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid));
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT SELECT, INSERT, UPDATE ON TABLE auth_action_tokens TO app_user;
            END IF;
        END
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION auth_create_action_token(
            p_email TEXT,
            p_purpose TEXT,
            p_token_hash TEXT,
            p_expires_at TIMESTAMPTZ
        )
        RETURNS TABLE(
            user_id UUID,
            tenant_id UUID,
            email TEXT,
            already_verified BOOLEAN
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_user_id UUID;
            v_tenant_id UUID;
            v_email TEXT;
            v_verified_at TIMESTAMPTZ;
        BEGIN
            IF p_purpose NOT IN ('email_verify', 'password_reset') THEN
                RAISE EXCEPTION 'Invalid auth token purpose';
            END IF;

            SELECT u.id, u.tenant_id, u.email, u.email_verified_at
            INTO v_user_id, v_tenant_id, v_email, v_verified_at
            FROM public.users AS u
            JOIN public.tenants AS t ON t.id = u.tenant_id
            WHERE lower(u.email) = lower(trim(p_email))
              AND t.is_active = true
            LIMIT 1
            FOR UPDATE OF u;

            IF v_user_id IS NULL THEN
                RETURN;
            END IF;

            IF p_purpose = 'email_verify' AND v_verified_at IS NOT NULL THEN
                user_id := v_user_id;
                tenant_id := v_tenant_id;
                email := v_email;
                already_verified := true;
                RETURN NEXT;
                RETURN;
            END IF;

            UPDATE public.auth_action_tokens AS tok
            SET used_at = now()
            WHERE tok.user_id = v_user_id
              AND tok.purpose = p_purpose
              AND tok.used_at IS NULL;

            INSERT INTO public.auth_action_tokens (
                user_id,
                tenant_id,
                purpose,
                token_hash,
                expires_at
            )
            VALUES (
                v_user_id,
                v_tenant_id,
                p_purpose,
                p_token_hash,
                p_expires_at
            );

            user_id := v_user_id;
            tenant_id := v_tenant_id;
            email := v_email;
            already_verified := (v_verified_at IS NOT NULL);
            RETURN NEXT;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION auth_verify_email_token(p_token_hash TEXT)
        RETURNS TABLE(
            user_id UUID,
            tenant_id UUID,
            email TEXT,
            email_verified_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_token_id UUID;
            v_user_id UUID;
            v_tenant_id UUID;
            v_email TEXT;
            v_verified_at TIMESTAMPTZ;
        BEGIN
            SELECT tok.id, u.id, u.tenant_id, u.email
            INTO v_token_id, v_user_id, v_tenant_id, v_email
            FROM public.auth_action_tokens AS tok
            JOIN public.users AS u ON u.id = tok.user_id
            JOIN public.tenants AS t ON t.id = u.tenant_id
            WHERE tok.token_hash = p_token_hash
              AND tok.purpose = 'email_verify'
              AND tok.used_at IS NULL
              AND tok.expires_at > now()
              AND t.is_active = true
            LIMIT 1
            FOR UPDATE OF tok, u;

            IF v_token_id IS NULL THEN
                RETURN;
            END IF;

            UPDATE public.auth_action_tokens AS tok
            SET used_at = now()
            WHERE tok.user_id = v_user_id
              AND tok.purpose = 'email_verify'
              AND tok.used_at IS NULL;

            UPDATE public.users AS u
            SET email_verified_at = COALESCE(u.email_verified_at, now())
            WHERE u.id = v_user_id
            RETURNING u.email_verified_at INTO v_verified_at;

            user_id := v_user_id;
            tenant_id := v_tenant_id;
            email := v_email;
            email_verified_at := v_verified_at;
            RETURN NEXT;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION auth_consume_password_reset_token(
            p_token_hash TEXT,
            p_new_password_hash TEXT
        )
        RETURNS TABLE(
            user_id UUID,
            tenant_id UUID,
            email TEXT
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_token_id UUID;
            v_user_id UUID;
            v_tenant_id UUID;
            v_email TEXT;
        BEGIN
            SELECT tok.id, u.id, u.tenant_id, u.email
            INTO v_token_id, v_user_id, v_tenant_id, v_email
            FROM public.auth_action_tokens AS tok
            JOIN public.users AS u ON u.id = tok.user_id
            JOIN public.tenants AS t ON t.id = u.tenant_id
            WHERE tok.token_hash = p_token_hash
              AND tok.purpose = 'password_reset'
              AND tok.used_at IS NULL
              AND tok.expires_at > now()
              AND t.is_active = true
            LIMIT 1
            FOR UPDATE OF tok, u;

            IF v_token_id IS NULL THEN
                RETURN;
            END IF;

            UPDATE public.auth_action_tokens AS tok
            SET used_at = now()
            WHERE tok.user_id = v_user_id
              AND tok.purpose = 'password_reset'
              AND tok.used_at IS NULL;

            UPDATE public.users AS u
            SET password_hash = p_new_password_hash
            WHERE u.id = v_user_id;

            user_id := v_user_id;
            tenant_id := v_tenant_id;
            email := v_email;
            RETURN NEXT;
        END;
        $$;
        """
    )

    op.execute(
        """
        REVOKE ALL ON FUNCTION auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM PUBLIC;
        REVOKE ALL ON FUNCTION auth_verify_email_token(TEXT) FROM PUBLIC;
        REVOKE ALL ON FUNCTION auth_consume_password_reset_token(TEXT, TEXT) FROM PUBLIC;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE EXECUTE ON FUNCTION auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM anon;
                REVOKE EXECUTE ON FUNCTION auth_verify_email_token(TEXT) FROM anon;
                REVOKE EXECUTE ON FUNCTION auth_consume_password_reset_token(TEXT, TEXT) FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE EXECUTE ON FUNCTION auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM authenticated;
                REVOKE EXECUTE ON FUNCTION auth_verify_email_token(TEXT) FROM authenticated;
                REVOKE EXECUTE ON FUNCTION auth_consume_password_reset_token(TEXT, TEXT) FROM authenticated;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT EXECUTE ON FUNCTION auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) TO app_user;
                GRANT EXECUTE ON FUNCTION auth_verify_email_token(TEXT) TO app_user;
                GRANT EXECUTE ON FUNCTION auth_consume_password_reset_token(TEXT, TEXT) TO app_user;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_consume_password_reset_token(TEXT, TEXT);")
    op.execute("DROP FUNCTION IF EXISTS auth_verify_email_token(TEXT);")
    op.execute("DROP FUNCTION IF EXISTS auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ);")
    op.drop_index("ix_auth_action_tokens_user_purpose", table_name="auth_action_tokens")
    op.drop_index("ix_auth_action_tokens_tenant_id", table_name="auth_action_tokens")
    op.drop_index("ix_auth_action_tokens_user_id", table_name="auth_action_tokens")
    op.drop_table("auth_action_tokens")
    op.drop_column("users", "email_verified_at")
