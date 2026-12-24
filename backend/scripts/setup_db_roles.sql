-- Run once as a PostgreSQL admin/superuser after creating the database
-- and after running `alembic upgrade head`.
--
-- IMPORTANT: The migration/table-owner role running `alembic upgrade head` MUST have
-- `SUPERUSER` or `BYPASSRLS` (Supabase's `postgres` role has `BYPASSRLS`), because
-- `FORCE ROW LEVEL SECURITY` on `tenants` and `users` would otherwise block the
-- `SECURITY DEFINER` auth functions (`auth_register_tenant_owner`, `auth_get_user_by_email`).
--
-- Replace 'change_me_app_password' with a strong password matching DATABASE_URL.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user
            LOGIN
            PASSWORD 'change_me_app_password'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOBYPASSRLS;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO app_user;

-- Standard operational tables (no DELETE granted: soft deactivation/archiving only)
GRANT SELECT, INSERT, UPDATE ON public.tenants, public.users, public.auth_action_tokens, public.plans, public.customers, public.subscriptions, public.automation_pending_prompts TO app_user;

-- Append-only ledger & log tables (physically forbid UPDATE and DELETE)
GRANT SELECT, INSERT ON public.payments, public.reminder_logs TO app_user;

-- Pre-auth & automation SECURITY DEFINER helpers: lock down from public/anon/authenticated, grant only to app_user
REVOKE ALL ON FUNCTION public.auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_get_user_by_email(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_verify_email_token(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.auth_consume_password_reset_token(TEXT, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.automation_get_tenant_by_whatsapp(TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.automation_list_active_tenants() FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE EXECUTE ON FUNCTION public.auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) FROM anon;
        REVOKE EXECUTE ON FUNCTION public.auth_get_user_by_email(TEXT) FROM anon;
        REVOKE EXECUTE ON FUNCTION public.auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM anon;
        REVOKE EXECUTE ON FUNCTION public.auth_verify_email_token(TEXT) FROM anon;
        REVOKE EXECUTE ON FUNCTION public.auth_consume_password_reset_token(TEXT, TEXT) FROM anon;
        REVOKE EXECUTE ON FUNCTION public.automation_get_tenant_by_whatsapp(TEXT) FROM anon;
        REVOKE EXECUTE ON FUNCTION public.automation_list_active_tenants() FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE EXECUTE ON FUNCTION public.auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) FROM authenticated;
        REVOKE EXECUTE ON FUNCTION public.auth_get_user_by_email(TEXT) FROM authenticated;
        REVOKE EXECUTE ON FUNCTION public.auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) FROM authenticated;
        REVOKE EXECUTE ON FUNCTION public.auth_verify_email_token(TEXT) FROM authenticated;
        REVOKE EXECUTE ON FUNCTION public.auth_consume_password_reset_token(TEXT, TEXT) FROM authenticated;
        REVOKE EXECUTE ON FUNCTION public.automation_get_tenant_by_whatsapp(TEXT) FROM authenticated;
        REVOKE EXECUTE ON FUNCTION public.automation_list_active_tenants() FROM authenticated;
    END IF;
END
$$;

GRANT EXECUTE ON FUNCTION public.auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) TO app_user;
GRANT EXECUTE ON FUNCTION public.auth_get_user_by_email(TEXT) TO app_user;
GRANT EXECUTE ON FUNCTION public.auth_create_action_token(TEXT, TEXT, TEXT, TIMESTAMPTZ) TO app_user;
GRANT EXECUTE ON FUNCTION public.auth_verify_email_token(TEXT) TO app_user;
GRANT EXECUTE ON FUNCTION public.auth_consume_password_reset_token(TEXT, TEXT) TO app_user;
GRANT EXECUTE ON FUNCTION public.automation_get_tenant_by_whatsapp(TEXT) TO app_user;
GRANT EXECUTE ON FUNCTION public.automation_list_active_tenants() TO app_user;
