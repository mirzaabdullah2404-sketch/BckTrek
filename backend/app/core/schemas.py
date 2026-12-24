from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel

MAX_MONEY_AMOUNT = Decimal("9999999999.99")


def parse_money_string(raw: str, *, allow_zero: bool = False) -> Decimal:
    """Parse a user-supplied decimal string into exact 2-decimal money within bounds."""
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError("Invalid numeric amount.") from exc
    if not dec.is_finite():
        raise ValueError("Invalid numeric amount.")
    if dec.as_tuple().exponent < -2:
        raise ValueError("Amount cannot have more than 2 decimal places.")
    if allow_zero:
        if dec < Decimal("0"):
            raise ValueError("Amount cannot be negative.")
    elif dec <= Decimal("0"):
        raise ValueError("Amount must be greater than 0.")
    if dec > MAX_MONEY_AMOUNT:
        raise ValueError(f"Amount exceeds maximum allowed ({MAX_MONEY_AMOUNT}).")
    return quantize_money(dec)


def reject_explicit_nulls(model: BaseModel, required_fields: Iterable[str]) -> None:
    """Reject PATCH payloads that explicitly pass null for non-nullable fields."""
    for field_name in required_fields:
        if field_name in model.model_fields_set and getattr(model, field_name) is None:
            raise ValueError(f"{field_name} cannot be null.")


def clean_required_text(value: str, field_label: str = "Value") -> str:
    """Strip surrounding whitespace and reject blank strings."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} cannot be empty.")
    return cleaned


def clean_optional_text(value: str | None) -> str | None:
    """Strip surrounding whitespace and convert empty strings to None."""
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def quantize_money(value: Decimal) -> Decimal:
    """Normalize a Decimal money value to exact 2 decimal places."""
    return value.quantize(Decimal("0.01"))


def quantize_optional_money(value: Decimal | None) -> Decimal | None:
    """Normalize an optional Decimal money value to 2 decimal places."""
    if value is None:
        return None
    return quantize_money(value)


def format_money(value: Decimal) -> str:
    """Format a Decimal money value as a fixed-2-decimal string for JSON."""
    return f"{value:.2f}"
