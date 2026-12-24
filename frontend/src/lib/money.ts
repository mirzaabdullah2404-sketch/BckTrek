export const MAX_MONEY_AMOUNT = 9999999999.99;
const MAX_MONEY_MINOR_UNITS = 999999999999;
const MONEY_PATTERN = /^(\d+(\.\d{1,2})?|\.\d{1,2})$/;

export function toMinorUnits(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed || !MONEY_PATTERN.test(trimmed)) {
    return null;
  }
  const normalized = trimmed.startsWith(".") ? `0${trimmed}` : trimmed;
  const [wholePart, fracPart = ""] = normalized.split(".");
  const paddedFrac = `${fracPart}00`.slice(0, 2);
  const units = Number(wholePart) * 100 + Number(paddedFrac);
  if (!Number.isSafeInteger(units) || units < 0 || units > MAX_MONEY_MINOR_UNITS) {
    return null;
  }
  return units;
}

export function compareMoney(a: string, b: string): number {
  const unitsA = toMinorUnits(a);
  const unitsB = toMinorUnits(b);
  if (unitsA === null || unitsB === null) {
    throw new Error("Invalid money amount compared.");
  }
  if (unitsA < unitsB) return -1;
  if (unitsA > unitsB) return 1;
  return 0;
}

export function formatCurrency(value: string, currency: string): string {
  return `${currency} ${value}`;
}

export function validateMoneyInput(
  raw: string,
  label: string,
  options?: { allowZero?: boolean },
): { value: string | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed || !MONEY_PATTERN.test(trimmed)) {
    return {
      value: null,
      error: `Enter a valid non-negative ${label.toLowerCase()} with up to 2 decimal places.`,
    };
  }
  const normalized = trimmed.startsWith(".") ? `0${trimmed}` : trimmed;
  const units = toMinorUnits(normalized);
  if (units === null) {
    return {
      value: null,
      error: `${label} must be between 0 and ${MAX_MONEY_AMOUNT}.`,
    };
  }
  if (options?.allowZero === false && units === 0) {
    return {
      value: null,
      error: `${label} must be greater than 0.`,
    };
  }
  return { value: normalized, error: null };
}
