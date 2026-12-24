import type { FeeStatus } from "../subscriptions/types";

export type PaymentMethod = "cash" | "bank_transfer" | "other";

export interface Payment {
  id: string;
  tenant_id: string;
  subscription_id: string;
  customer_id: string;
  amount: string;
  billing_period: string;
  payment_method: PaymentMethod;
  source: "web" | "whatsapp";
  note: string | null;
  idempotency_key: string | null;
  paid_at: string;
  created_at: string;
}

export interface PaymentRecordResult {
  payment: Payment;
  agreed_price: string;
  paid_this_month: string;
  pending_balance: string;
  fee_status: FeeStatus;
  idempotent_replay: boolean;
}

export interface SubscriptionPaymentsResponse {
  subscription_id: string;
  billing_period: string;
  agreed_price: string;
  paid_this_month: string;
  pending_balance: string;
  fee_status: FeeStatus;
  can_record_payment: boolean;
  payments: Payment[];
}
