from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.database import DbDep, InactiveTenantError
from app.modules.auth.router import auth_router, workspace_router
from app.modules.automation.router import router as automation_router
from app.modules.customers.router import router as customers_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.payments.router import router as payments_router
from app.modules.plans.router import router as plans_router
from app.modules.subscriptions.router import router as subscriptions_router


def create_app() -> FastAPI:
    settings = get_settings()
    is_dev = settings.APP_ENV.lower() == "development"
    app = FastAPI(
        title="Membership & Subscription Management API",
        version="1.0.0",
        docs_url="/docs" if is_dev else None,
        redoc_url="/redoc" if is_dev else None,
        openapi_url="/openapi.json" if is_dev else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Automation-Secret"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith("/api/v1/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(InactiveTenantError)
    async def inactive_tenant_handler(request: Request, exc: InactiveTenantError):
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "This workspace is inactive."},
        )

    app.include_router(auth_router)
    app.include_router(workspace_router)
    app.include_router(plans_router)
    app.include_router(customers_router)
    app.include_router(subscriptions_router)
    app.include_router(payments_router)
    app.include_router(dashboard_router)
    app.include_router(automation_router)

    @app.get("/health", tags=["system"])
    def health_check(db: DbDep) -> dict[str, str]:
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database unavailable.",
            ) from exc
        return {"status": "ok"}

    return app


app = create_app()
