import { API_BASE_URL, ApiError, api } from "./client";

export type ExitStatus = "SUBMITTED" | "NOTICE" | "CLEARANCE" | "FNF_PENDING" | "COMPLETED";
export type ClearanceStatus = "PENDING" | "CLEARED" | "EXCEPTION";
export type FnfStatus = "PENDING" | "IN_PROGRESS" | "COMPLETED";
export type LetterKind = "relieving" | "experience";

export interface ExitSummary {
  resignations: number;
  on_notice: number;
  clearance_pending: number;
  fnf_pending: number;
  exited_this_month: number;
  chart: { submitted: number; on_notice: number; clearance: number; fnf: number; completed: number };
}

export interface ExitRow {
  id: string;
  employment_id: string;
  employee_number: string;
  name: string;
  department: string | null;
  last_working_date: string;
  notice_end: string;
  clearance: string;
  fnf_status: FnfStatus;
  status: ExitStatus;
  exception_reason: string | null;
}

export interface ExitPage {
  summary: ExitSummary;
  total: number;
  limit: number;
  offset: number;
  items: ExitRow[];
}

export interface ClearanceItem {
  id: string;
  category: string;
  item_name: string;
  status: ClearanceStatus;
  remarks: string | null;
  cleared_at: string | null;
}

export interface ExitDetail {
  id: string;
  employment_id: string;
  employee_number: string;
  name: string;
  department: string | null;
  designation: string | null;
  hire_date: string | null;
  employment_state: string;
  resignation_date: string;
  notice_period_days: number;
  expected_lwd: string;
  approved_lwd: string | null;
  reason: string | null;
  status: ExitStatus;
  rehire_eligible: boolean;
  exception_reason: string | null;
  notes: string | null;
  clearance: ClearanceItem[];
  interview: {
    reason_for_leaving: string | null;
    feedback: string | null;
    suggestions: string | null;
    recommend_company: boolean;
    rehire_eligible: boolean;
  } | null;
  fnf: {
    status: FnfStatus;
    remarks: string | null;
    relieving_letter: boolean;
    experience_letter: boolean;
  } | null;
}

function query(params: Record<string, string | number | undefined>) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

async function blobDownload(path: string, filename: string, method = "GET") {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    credentials: "include",
    headers: { "X-HRMS-Session": "cookie" },
    signal: AbortSignal.timeout(60_000),
  });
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
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

export const exitApi = {
  list: (params: { q?: string; department?: string; status?: string; limit?: number; offset?: number }) =>
    api.get<ExitPage>(`/v1/exits${query(params)}`),
  get: (id: string) => api.get<ExitDetail>(`/v1/exits/${id}`),
  create: (body: { employment_id: string; resignation_date: string; notice_period_days: number; reason?: string; notes?: string }) =>
    api.post<ExitDetail>("/v1/exits", body),
  clearance: (id: string, itemId: string, body: { status: ClearanceStatus; remarks?: string }) =>
    api.put<ExitDetail>(`/v1/exits/${id}/clearance/${itemId}`, body),
  interview: (id: string, body: NonNullable<ExitDetail["interview"]>) =>
    api.put<ExitDetail>(`/v1/exits/${id}/interview`, body),
  fnf: (id: string, body: { status: FnfStatus; remarks?: string }) =>
    api.put<ExitDetail>(`/v1/exits/${id}/fnf`, body),
  exception: (id: string, exception_reason: string) =>
    api.post<ExitDetail>(`/v1/exits/${id}/exception`, { exception_reason }),
  complete: (id: string) => api.post<ExitDetail>(`/v1/exits/${id}/complete`, {}),
  downloadCsv: (params: { q?: string; department?: string; status?: string }) =>
    blobDownload(`/v1/exits${query({ ...params, format: "csv" })}`, "exits.csv"),
  generateLetter: (id: string, kind: LetterKind) =>
    blobDownload(
      `/v1/exits/${id}/letters/${kind}`,
      kind === "relieving" ? "relieving-letter.pdf" : "experience-letter.pdf",
      "POST",
    ),
  async uploadLetter(id: string, kind: LetterKind, file: File) {
    const body = new FormData();
    body.append("file", file);
    const response = await fetch(`${API_BASE_URL}/v1/exits/${id}/letters/${kind}/upload`, {
      method: "POST",
      credentials: "include",
      headers: { "X-HRMS-Session": "cookie" },
      body,
      signal: AbortSignal.timeout(60_000),
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new ApiError(
        response.status,
        payload.code ?? "UPLOAD_FAILED",
        typeof payload.detail === "string" ? payload.detail : "Couldn’t upload the letter",
      );
    }
    return response.json() as Promise<ExitDetail>;
  },
};
