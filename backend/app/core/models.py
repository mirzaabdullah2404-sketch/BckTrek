"""Central import point for all SQLAlchemy models so Alembic sees every table."""

from app.modules.auth.models import AuthActionToken, Tenant, User
from app.modules.automation.models import AutomationPendingPrompt, ReminderLog
from app.modules.customers.models import Customer
from app.modules.payments.models import Payment
from app.modules.plans.models import Plan
from app.modules.subscriptions.models import Subscription

__all__ = [
    "Tenant",
    "User",
    "AuthActionToken",
    "Plan",
    "Customer",
    "Subscription",
    "Payment",
    "AutomationPendingPrompt",
    "ReminderLog",
]
