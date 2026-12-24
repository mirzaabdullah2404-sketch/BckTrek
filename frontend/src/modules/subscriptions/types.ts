export type FeeStatus = "paid" | "partial" | "due" | "overdue";

export interface Subscription {
  id: string;
  tenant_id: string;
  customer_id: string;
  plan_id: string;
  plan_name: string;
  agreed_price: string;
  discount_note: string | null;
  billing_anchor_day: number;
  status: "active" | "past_due" | "expired" | "cancelled";
  started_at: string;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  created_at: string;
}

export interface ExitSummary {
  subscription_id: string;
  billing_period: string;
  agreed_price: string;
  paid_this_month: string;
  pending_balance: string;
  fee_status: FeeStatus;
}
