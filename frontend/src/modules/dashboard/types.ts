import type { FeeStatus } from "../subscriptions/types";

export type DashboardTab = "all" | "paid" | "partial" | "unpaid" | "former";
export type DashboardFeeStatus = FeeStatus | "no_plan" | "former";

export interface DashboardSummary {
  billing_period: string;
  active_students_count: number;
  collected_this_month: string;
  total_pending: string;
  overdue_count: number;
}

export interface DashboardExitBalance {
  subscription_id: string;
  plan_name: string;
  agreed_price: string;
  paid_this_month: string;
  pending_balance: string;
}

export interface DashboardStudentRow {
  customer_id: string;
  full_name: string;
  phone: string;
  subscription_id: string | null;
  settleable_subscription_id: string | null;
  plan_name: string | null;
  agreed_price: string | null;
  paid_this_month: string;
  pending_balance: string | null;
  fee_status: DashboardFeeStatus;
  exit_balances: DashboardExitBalance[];
}
