export type BadgeFeeStatus = "paid" | "partial" | "due" | "overdue" | "no_plan" | "former";

export function feeStatusBadgeClass(status: BadgeFeeStatus): string {
  switch (status) {
    case "paid":
      return "bg-emerald-50 text-emerald-700";
    case "partial":
      return "bg-amber-50 text-amber-800";
    case "overdue":
      return "bg-red-50 text-red-700";
    case "due":
      return "bg-slate-100 text-slate-700";
    case "no_plan":
      return "bg-indigo-50 text-indigo-700";
    case "former":
    default:
      return "bg-slate-100 text-slate-500";
  }
}

export function feeStatusLabel(status: BadgeFeeStatus): string {
  switch (status) {
    case "no_plan":
      return "No Plan";
    case "former":
      return "Former";
    default:
      return status.charAt(0).toUpperCase() + status.slice(1);
  }
}
