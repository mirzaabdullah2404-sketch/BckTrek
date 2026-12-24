export interface ActiveSubscriptionSummary {
  id: string;
  plan_id: string;
  plan_name: string;
  agreed_price: string;
  discount_note: string | null;
  status: string;
}

export interface Customer {
  id: string;
  tenant_id: string;
  full_name: string;
  phone: string;
  guardian_name: string | null;
  guardian_phone: string | null;
  status: "active" | "inactive";
  notes: string | null;
  created_at: string;
  active_subscription?: ActiveSubscriptionSummary | null;
}

export interface CustomerDetail extends Customer {
  active_subscription: ActiveSubscriptionSummary | null;
}
