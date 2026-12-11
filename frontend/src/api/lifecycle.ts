import { API_BASE_URL, ApiError, api } from "./client";

export type LifecycleKind =
  | "PROBATION" | "CONFIRMATION" | "INCREMENT" | "PROMOTION" | "CONTRACT_RENEWAL";

export type LifecycleStatus = "UPCOMING" | "DUE_SOON" | "OVERDUE" | "COMPLETED" | "EXCEPTION";

export interface LifecycleSummary {
  probation_due: number;
  confirmation_due: number;
  increment_due: number;
  promotion_due: number;
  overdue: number;
  chart: { open: number; in_progress: number; completed: number; pending: number; overdue: number };
}

export interface LifecycleMilestone {
  id: string;
  employment_id: string;
  employee_number: string;
  name: string;
  department: string | null;
  employment_state: string;
  hire_date: string;
  legal_entity_id: string;
  job_id: string | null;
  designation: string | null;
  grade_id: string | null;
  grade: string | null;
  position_id: string | null;
  position_title: string | null;
  manager_employment_id: string | null;
  kind: LifecycleKind;
  due_date: string;
  days_left: number;
  status: LifecycleStatus;
  owner_name: string | null;
  exception_reason: string | null;
}

export interface LifecyclePage {
  summary: LifecycleSummary;
  total: number;
  limit: number;
  offset: number;
  items: LifecycleMilestone[];
}

export interface LifecyclePolicy {
  id: string | null;
  legal_entity_id: string | null;
  employee_type: string | null;
  probation_days: number;
  increment_cycle_months: number;
  reminder_offsets: number[];
  version: number;
  is_default: boolean;
  due_soon_days: number;
}

function query(params: Record<string, string | number | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const lifecycleApi = {
  list: (params: {
    q?: string;
    department?: string;
    kind?: string;
    status?: string;
    limit?: number;
    offset?: number;
  }) => api.get<LifecyclePage>(`/v1/lifecycle/milestones${query(params)}`),
  create: (body: { employment_id: string; kind: LifecycleKind; due_date: string }) =>
    api.post<{ id: string; status: LifecycleStatus }>("/v1/lifecycle/milestones", body),
  exception: (id: string, reason: string) =>
    api.post<{ id: string; status: LifecycleStatus }>(`/v1/lifecycle/milestones/${id}/exception`, { reason }),
  policy: () => api.get<LifecyclePolicy>("/v1/lifecycle/policy"),
  async downloadCsv(params: { q?: string; department?: string; kind?: string; status?: string }) {
    const response = await fetch(
      `${API_BASE_URL}/v1/lifecycle/milestones${query({ ...params, format: "csv" })}`,
      { credentials: "include", headers: { "X-HRMS-Session": "cookie" }, signal: AbortSignal.timeout(60_000) },
    );
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new ApiError(
        response.status,
        body.code ?? "EXPORT_FAILED",
        typeof body.detail === "string" ? body.detail : "Couldn’t download the file",
      );
    }
    const href = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = href;
    link.download = "employee-lifecycle.csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  },
};
