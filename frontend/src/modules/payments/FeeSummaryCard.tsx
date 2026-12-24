import { feeStatusLabel, type BadgeFeeStatus } from "../../lib/feeStatus";
import { compareMoney, formatCurrency } from "../../lib/money";

interface Props {
  currency: string;
  agreedPrice: string;
  paidThisMonth: string;
  pendingBalance: string;
  balanceLabel?: string;
  feeStatus?: BadgeFeeStatus;
  className?: string;
}

export function FeeSummaryCard({
  currency,
  agreedPrice,
  paidThisMonth,
  pendingBalance,
  balanceLabel = "Remaining Balance",
  feeStatus,
  className = "",
}: Props) {
  const hasPending = compareMoney(pendingBalance, "0.00") > 0;
  return (
    <div
      className={`rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm space-y-1.5 ${className}`}
    >
      <div className="flex justify-between">
        <span className="text-slate-600">Agreed Monthly Fee:</span>
        <span className="font-medium text-slate-900">
          {formatCurrency(agreedPrice, currency)}
        </span>
      </div>
      <div className="flex justify-between">
        <span className="text-slate-600">Paid This Month:</span>
        <span className="font-medium text-slate-900">
          {formatCurrency(paidThisMonth, currency)}
        </span>
      </div>
      <div className="flex justify-between border-t border-slate-200 pt-1.5">
        <span className="font-medium text-slate-700">{balanceLabel}:</span>
        <span
          className={`font-semibold ${hasPending ? "text-amber-700" : "text-emerald-700"}`}
        >
          {formatCurrency(pendingBalance, currency)}
          {feeStatus ? ` (${feeStatusLabel(feeStatus)})` : ""}
        </span>
      </div>
    </div>
  );
}
