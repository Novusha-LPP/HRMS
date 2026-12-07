import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, FormEvent } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import {
  ChevronLeft, ChevronRight, ClipboardCheck, Download, Eye, LogOut, MoreVertical, Pencil, Plus, Search, Wallet,
} from "lucide-react";
import { exitApi } from "../api/exit";
import type { ClearanceStatus, ExitDetail, ExitRow, ExitStatus, FnfStatus } from "../api/exit";
import { orgApi } from "../api/org";
import { peopleApi } from "../api/people";
import { Sheet } from "../components/ui/Overlay";
import { useToast, errorMessage } from "../components/ui/Toast";

const PAGE = 10;
const CATEGORIES = ["DEPARTMENT", "IT", "ADMIN", "ACCOUNTS", "HR"] as const;

const METRICS: {
  key: "resignations" | "on_notice" | "clearance_pending" | "fnf_pending" | "exited_this_month";
  label: string;
  status: "" | ExitStatus;
  accent: string;
  tint: string;
  icon: typeof LogOut;
}[] = [
  { key: "resignations", label: "Resignations", status: "", accent: "#2563eb", tint: "#eaf2ff", icon: LogOut },
  { key: "on_notice", label: "On Notice", status: "NOTICE", accent: "#16a34a", tint: "#e9f9ef", icon: ClipboardCheck },
  { key: "clearance_pending", label: "Clearance Pending", status: "CLEARANCE", accent: "#dc2626", tint: "#fff0f0", icon: ClipboardCheck },
  { key: "fnf_pending", label: "F&F Pending", status: "FNF_PENDING", accent: "#7c3aed", tint: "#f3edff", icon: Wallet },
  { key: "exited_this_month", label: "Exited This Month", status: "COMPLETED", accent: "#d97706", tint: "#fff6e8", icon: LogOut },
];

const BARS: { key: "submitted" | "on_notice" | "clearance" | "fnf" | "completed"; label: string; status: ExitStatus }[] = [
  { key: "submitted", label: "Submitted", status: "SUBMITTED" },
  { key: "on_notice", label: "On Notice", status: "NOTICE" },
  { key: "clearance", label: "Clearance", status: "CLEARANCE" },
  { key: "fnf", label: "F&F", status: "FNF_PENDING" },
  { key: "completed", label: "Completed", status: "COMPLETED" },
];

const FNF_LABEL: Record<FnfStatus, string> = {
  PENDING: "Pending",
  IN_PROGRESS: "In progress",
  COMPLETED: "Completed",
};

function day(value: string | null | undefined) {
  if (!value) return "—";
  return format(parseISO(value), "dd MMM yyyy");
}

export function ExitManagementPage() {
  const toast = useToast();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [department, setDepartment] = useState("");
  const [status, setStatus] = useState<"" | ExitStatus>("");
  const [page, setPage] = useState(0);
  const [adding, setAdding] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [exceptionFor, setExceptionFor] = useState<ExitRow | null>(null);

  useEffect(() => { setPage(0); }, [q, department, status]);

  const departments = useMemo(() => {
    return { queryKey: ["org-units"] as const, queryFn: () => orgApi.listOrgUnits() };
  }, []);
  const units = useQuery(departments);
  const departmentNames = useMemo(
    () => [...new Set((units.data ?? []).filter((u) => u.type === "DEPARTMENT").map((u) => u.name))].sort(),
    [units.data],
  );

  const list = useQuery({
    queryKey: ["exits", q, department, status, page],
    queryFn: () => exitApi.list({
      q: q || undefined,
      department: department || undefined,
      status: status || undefined,
      limit: PAGE,
      offset: page * PAGE,
    }),
  });

  const summary = list.data?.summary;
  const chart = summary?.chart;
  const maxBar = Math.max(1, ...(chart ? BARS.map((bar) => chart[bar.key]) : [1]));
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));

  const exportCsv = useMutation({
    mutationFn: () => exitApi.downloadCsv({
      q: q || undefined, department: department || undefined, status: status || undefined,
    }),
    onError: (error) => toast.error(errorMessage(error)),
  });

  return (
    <div className="ex-page">
      <style>{CSS}</style>
      <nav className="ex-crumb" aria-label="Breadcrumb">
        <Link to="/dashboard">Home</Link>
        <span>/</span>
        <span>Exit Management</span>
      </nav>
      <header className="ex-head">
        <div>
          <h1>Exit Management</h1>
          <p>Manage resignation, notice, clearance, handover and full &amp; final settlement.</p>
        </div>
        <div className="ex-actions">
          <button type="button" className="ex-export" onClick={() => exportCsv.mutate()} disabled={exportCsv.isPending}>
            <Download size={15} /> Export
          </button>
          <button type="button" className="ex-add" onClick={() => setAdding(true)}>
            <Plus size={15} /> Add Resignation
          </button>
        </div>
      </header>

      <section className="ex-metrics" aria-label="Summary">
        {METRICS.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.key}
              type="button"
              className="ex-metric"
              style={{ "--ex-accent": card.accent, "--ex-tint": card.tint } as CSSProperties}
              onClick={() => setStatus(card.status)}
            >
              <span className="ex-metric-icon"><Icon size={18} /></span>
              <span className="ex-metric-label">{card.label}</span>
              <strong>{summary?.[card.key] ?? 0}</strong>
            </button>
          );
        })}
      </section>

      <div className="ex-filters">
        <label className="ex-search">
          <Search size={15} />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name or employee ID" aria-label="Search" />
        </label>
        <select aria-label="Department" value={department} onChange={(e) => setDepartment(e.target.value)}>
          <option value="">All departments</option>
          {departmentNames.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value as "" | ExitStatus)}>
          <option value="">All statuses</option>
          {BARS.map((bar) => <option key={bar.status} value={bar.status}>{bar.label}</option>)}
        </select>
        <button type="button" className="ex-reset" onClick={() => { setQ(""); setDepartment(""); setStatus(""); }}>Reset</button>
      </div>

      <section className="ex-panel" aria-labelledby="ex-records">
        <header className="ex-panel-head">
          <h2 id="ex-records">Exit Management Records</h2>
          <p>{total} record{total === 1 ? "" : "s"}</p>
        </header>
        <div className="ex-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Employee ID</th>
                <th>Name</th>
                <th>Department</th>
                <th>Last Working Date</th>
                <th>Notice End</th>
                <th>Clearance</th>
                <th>F&amp;F</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {(list.data?.items ?? []).map((row) => (
                <tr key={row.id} onClick={() => setOpenId(row.id)} style={{ cursor: "pointer" }}>
                  <td>{row.employee_number}</td>
                  <td className="ex-name">{row.name}</td>
                  <td>{row.department ?? "—"}</td>
                  <td>{day(row.last_working_date)}</td>
                  <td>{day(row.notice_end)}</td>
                  <td>{row.clearance}</td>
                  <td>{FNF_LABEL[row.fnf_status] ?? row.fnf_status}</td>
                  <td onClick={(e) => e.stopPropagation()}>
                    <RowActions
                      row={row}
                      onView={() => setOpenId(row.id)}
                      onException={() => setExceptionFor(row)}
                      onComplete={async () => {
                        try {
                          await exitApi.complete(row.id);
                          toast.success("Exit completed.");
                          qc.invalidateQueries({ queryKey: ["exits"] });
                        } catch (error) {
                          toast.error(errorMessage(error));
                        }
                      }}
                    />
                  </td>
                </tr>
              ))}
              {!list.isLoading && (list.data?.items.length ?? 0) === 0 && (
                <tr><td className="ex-empty" colSpan={8}>No exit records match these filters.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <footer className="ex-pager">
          <button type="button" disabled={page === 0} onClick={() => setPage((p) => p - 1)} aria-label="Previous page"><ChevronLeft size={16} /></button>
          <span>Page {Math.min(page + 1, pages)} of {pages}</span>
          <button type="button" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)} aria-label="Next page"><ChevronRight size={16} /></button>
        </footer>
      </section>

      <section className="ex-panel" aria-labelledby="ex-insights">
        <header className="ex-panel-head">
          <h2 id="ex-insights">Visual Insights</h2>
          <p>Interactive snapshot</p>
        </header>
        <div className="ex-chart" role="list">
          {BARS.map((bar) => {
            const count = chart?.[bar.key] ?? 0;
            const height = Math.max(5, Math.round((count / maxBar) * 108));
            return (
              <button key={bar.key} type="button" role="listitem" className="ex-col" onClick={() => setStatus(bar.status)}>
                <span className="ex-col-count">{count}</span>
                <span className="ex-bar" style={{ height }} />
                <span className="ex-col-label">{bar.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      {adding && <AddResignation onClose={() => setAdding(false)} />}
      {openId && <ExitDrawer exitId={openId} onClose={() => setOpenId(null)} />}
      {exceptionFor && <ExceptionSheet row={exceptionFor} onClose={() => setExceptionFor(null)} />}
    </div>
  );
}

function RowActions({ row, onView, onException, onComplete }: {
  row: ExitRow;
  onView: () => void;
  onException: () => void;
  onComplete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const done = row.status === "COMPLETED";
  return (
    <div className="ex-row-actions">
      <button type="button" className="ex-icon-btn" aria-label="View" onClick={onView}><Eye size={15} /></button>
      <button type="button" className="ex-icon-btn" aria-label="Edit" onClick={onView}><Pencil size={15} /></button>
      <button
        ref={buttonRef}
        type="button"
        className="ex-icon-btn"
        aria-label="More actions"
        aria-expanded={open}
        onClick={() => {
          const rect = buttonRef.current?.getBoundingClientRect();
          if (rect) setPos({ top: rect.bottom + 6, left: Math.max(8, rect.right - 188) });
          setOpen((v) => !v);
        }}
      >
        <MoreVertical size={15} />
      </button>
      {open && createPortal(
        <>
          <button type="button" aria-label="Close menu" onClick={() => setOpen(false)} style={{ position: "fixed", inset: 0, zIndex: 39, background: "transparent", border: 0 }} />
          <div className="ex-menu" style={{ top: pos.top, left: pos.left }}>
            <button type="button" disabled={done} onClick={() => { setOpen(false); onComplete(); }}>Complete Exit</button>
            <button type="button" disabled={done} onClick={() => { setOpen(false); onException(); }}>Mark Exception</button>
          </div>
        </>,
        document.body,
      )}
    </div>
  );
}

function AddResignation({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const people = useQuery({ queryKey: ["employees"], queryFn: () => peopleApi.listAllEmployees() });
  const [employmentId, setEmploymentId] = useState("");
  const [resignationDate, setResignationDate] = useState("");
  const [noticeDays, setNoticeDays] = useState("30");
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => exitApi.create({
      employment_id: employmentId,
      resignation_date: resignationDate,
      notice_period_days: Number(noticeDays),
      reason: reason || undefined,
    }),
    onSuccess: () => {
      toast.success("Resignation recorded.");
      qc.invalidateQueries({ queryKey: ["exits"] });
      onClose();
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (employmentId && resignationDate) save.mutate();
  };
  const choices = (people.data ?? []).filter((p) => p.employment_state !== "SEPARATED");
  return (
    <Sheet open onClose={onClose} title="Add Resignation" description="Places the employee on notice and opens the clearance checklist."
      footer={<>
        <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        <button className="btn-primary" type="submit" form="ex-add" disabled={!employmentId || !resignationDate || save.isPending}>
          {save.isPending ? "Saving…" : "Add Resignation"}
        </button>
      </>}>
      <form id="ex-add" className="space-y-4" onSubmit={submit}>
        <div>
          <label className="label" htmlFor="ex-emp">Employee</label>
          <select id="ex-emp" className="input" value={employmentId} onChange={(e) => setEmploymentId(e.target.value)}>
            <option value="">Choose…</option>
            {choices.map((p) => <option key={p.id} value={p.id}>{p.full_name ?? p.employee_number} · {p.employee_number}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="ex-date">Resignation date</label>
          <input id="ex-date" type="date" className="input" value={resignationDate} onChange={(e) => setResignationDate(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="ex-notice">Notice period (days)</label>
          <input id="ex-notice" type="number" min={0} max={365} className="input" value={noticeDays} onChange={(e) => setNoticeDays(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="ex-reason">Reason</label>
          <textarea id="ex-reason" className="input" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
      </form>
    </Sheet>
  );
}

function ExitDrawer({ exitId, onClose }: { exitId: string; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [tab, setTab] = useState<"clearance" | "interview" | "fnf">("clearance");
  const detail = useQuery({ queryKey: ["exit", exitId], queryFn: () => exitApi.get(exitId) });
  const row = detail.data;
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["exit", exitId] });
    qc.invalidateQueries({ queryKey: ["exits"] });
  };
  const pending = (row?.clearance ?? []).some((item) => item.status === "PENDING");
  const blocked = pending && !row?.exception_reason;
  const complete = useMutation({
    mutationFn: () => exitApi.complete(exitId),
    onSuccess: () => { toast.success("Exit completed."); refresh(); },
    onError: (error) => toast.error(errorMessage(error)),
  });
  return (
    <Sheet
      open
      onClose={onClose}
      className="max-w-xl"
      title={row?.name ?? "Exit"}
      description={row ? `${row.employee_number} · ${row.department ?? "No department"}` : "Loading…"}
      footer={<>
        <button type="button" className="btn-secondary" onClick={onClose}>Close</button>
        <button type="button" className="btn-primary" disabled={!row || row.status === "COMPLETED" || complete.isPending} onClick={() => complete.mutate()}>
          {complete.isPending ? "Completing…" : "Complete Exit"}
        </button>
      </>}
    >
      {blocked && (
        <p className="mb-3 rounded-lg border border-line bg-muted px-3 py-2 text-[13px] text-danger">
          Clearance is still pending. Clear every item, or record an approved exception with a reason, before completing the exit.
        </p>
      )}
      <div className="mb-4 flex gap-2 text-[13px] font-semibold">
        {(["clearance", "interview", "fnf"] as const).map((key) => (
          <button
            key={key}
            type="button"
            className={tab === key ? "btn-primary" : "btn-secondary"}
            onClick={() => setTab(key)}
          >
            {key === "clearance" ? "Clearance & Handover" : key === "interview" ? "Exit Interview" : "F&F & Letters"}
          </button>
        ))}
      </div>
      {row && tab === "clearance" && <ClearanceTab row={row} onSaved={refresh} />}
      {row && tab === "interview" && <InterviewTab row={row} onSaved={refresh} />}
      {row && tab === "fnf" && <FnfTab row={row} onSaved={refresh} />}
    </Sheet>
  );
}

function ClearanceTab({ row, onSaved }: { row: ExitDetail; onSaved: () => void }) {
  const toast = useToast();
  const save = useMutation({
    mutationFn: (item: { id: string; status: ClearanceStatus; remarks: string }) =>
      exitApi.clearance(row.id, item.id, { status: item.status, remarks: item.remarks }),
    onSuccess: () => onSaved(),
    onError: (error) => toast.error(errorMessage(error)),
  });
  return (
    <div className="space-y-4">
      {CATEGORIES.map((category) => {
        const items = row.clearance.filter((item) => item.category === category);
        if (items.length === 0) return null;
        return (
          <section key={category}>
            <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-fg-subtle">{category}</h3>
            <div className="space-y-3">
              {items.map((item) => (
                <ClearanceRow key={item.id} item={item} disabled={row.status === "COMPLETED" || save.isPending} onChange={(status, remarks) => save.mutate({ id: item.id, status, remarks })} />
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

function ClearanceRow({ item, disabled, onChange }: {
  item: { id: string; item_name: string; status: ClearanceStatus; remarks: string | null };
  disabled: boolean;
  onChange: (status: ClearanceStatus, remarks: string) => void;
}) {
  const [remarks, setRemarks] = useState(item.remarks ?? "");
  return (
    <div className="rounded-lg border border-line p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="text-[13px] font-semibold">{item.item_name}</span>
        <span className="flex gap-1">
          {(["PENDING", "CLEARED", "EXCEPTION"] as const).map((status) => (
            <button
              key={status}
              type="button"
              disabled={disabled}
              className={item.status === status ? "btn-primary" : "btn-secondary"}
              onClick={() => onChange(status, remarks)}
            >
              {status === "PENDING" ? "Pending" : status === "CLEARED" ? "Cleared" : "Exception"}
            </button>
          ))}
        </span>
      </div>
      <input className="input" value={remarks} disabled={disabled} placeholder="Remarks" onChange={(e) => setRemarks(e.target.value)} onBlur={() => { if (remarks !== (item.remarks ?? "")) onChange(item.status, remarks); }} />
    </div>
  );
}

function InterviewTab({ row, onSaved }: { row: ExitDetail; onSaved: () => void }) {
  const toast = useToast();
  const interview = row.interview;
  const [reason, setReason] = useState(interview?.reason_for_leaving ?? "");
  const [feedback, setFeedback] = useState(interview?.feedback ?? "");
  const [suggestions, setSuggestions] = useState(interview?.suggestions ?? "");
  const [recommend, setRecommend] = useState(interview?.recommend_company ?? false);
  const [rehire, setRehire] = useState(interview?.rehire_eligible ?? false);
  const save = useMutation({
    mutationFn: () => exitApi.interview(row.id, {
      reason_for_leaving: reason,
      feedback,
      suggestions,
      recommend_company: recommend,
      rehire_eligible: rehire,
    }),
    onSuccess: () => { toast.success("Interview saved."); onSaved(); },
    onError: (error) => toast.error(errorMessage(error)),
  });
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <label className="label">Reason for leaving<textarea className="input mt-1" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      <label className="label">Feedback<textarea className="input mt-1" rows={3} value={feedback} onChange={(e) => setFeedback(e.target.value)} /></label>
      <label className="label">Suggestions<textarea className="input mt-1" rows={3} value={suggestions} onChange={(e) => setSuggestions(e.target.value)} /></label>
      <label className="label">Eligible for rehire
        <select className="input mt-1" value={rehire ? "yes" : "no"} onChange={(e) => setRehire(e.target.value === "yes")}>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </select>
      </label>
      <label className="flex items-center gap-2 text-[13px]">
        <input type="checkbox" checked={recommend} onChange={(e) => setRecommend(e.target.checked)} />
        Would recommend the company
      </label>
      <button type="submit" className="btn-primary" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save interview"}</button>
    </form>
  );
}

function FnfTab({ row, onSaved }: { row: ExitDetail; onSaved: () => void }) {
  const toast = useToast();
  const [status, setStatus] = useState<FnfStatus>(row.fnf?.status ?? "PENDING");
  const [remarks, setRemarks] = useState(row.fnf?.remarks ?? "");
  const save = useMutation({
    mutationFn: () => exitApi.fnf(row.id, { status, remarks }),
    onSuccess: () => { toast.success("F&F updated."); onSaved(); },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const letter = useMutation({
    mutationFn: (kind: "relieving" | "experience") => exitApi.generateLetter(row.id, kind),
    onSuccess: () => { toast.success("Letter downloaded."); onSaved(); },
    onError: (error) => toast.error(errorMessage(error)),
  });
  const upload = useMutation({
    mutationFn: ({ kind, file }: { kind: "relieving" | "experience"; file: File }) => exitApi.uploadLetter(row.id, kind, file),
    onSuccess: () => { toast.success("Signed copy stored."); onSaved(); },
    onError: (error) => toast.error(errorMessage(error)),
  });
  return (
    <div className="space-y-4">
      <label className="label">F&amp;F status
        <select className="input mt-1" value={status} onChange={(e) => setStatus(e.target.value as FnfStatus)}>
          <option value="PENDING">Pending</option>
          <option value="IN_PROGRESS">In progress</option>
          <option value="COMPLETED">Completed</option>
        </select>
      </label>
      <label className="label">Remarks<textarea className="input mt-1" rows={3} value={remarks} onChange={(e) => setRemarks(e.target.value)} /></label>
      <button type="button" className="btn-primary" disabled={save.isPending} onClick={() => save.mutate()}>Update F&amp;F</button>
      <div className="grid gap-3 sm:grid-cols-2">
        <LetterCard title="Relieving letter" ready={row.fnf?.relieving_letter ?? false} busy={letter.isPending || upload.isPending}
          onGenerate={() => letter.mutate("relieving")}
          onUpload={(file) => upload.mutate({ kind: "relieving", file })} />
        <LetterCard title="Experience letter" ready={row.fnf?.experience_letter ?? false} busy={letter.isPending || upload.isPending}
          onGenerate={() => letter.mutate("experience")}
          onUpload={(file) => upload.mutate({ kind: "experience", file })} />
      </div>
    </div>
  );
}

function LetterCard({ title, ready, busy, onGenerate, onUpload }: {
  title: string;
  ready: boolean;
  busy: boolean;
  onGenerate: () => void;
  onUpload: (file: File) => void;
}) {
  return (
    <div className="rounded-lg border border-line p-3">
      <div className="mb-2 text-[13px] font-semibold">{title}</div>
      <p className="mb-2 text-[12px] text-fg-subtle">{ready ? "A copy is stored." : "Not generated yet."}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-primary" disabled={busy} onClick={onGenerate}>Generate PDF</button>
        <label className="btn-secondary cursor-pointer">
          Upload Signed Copy
          <input type="file" accept="application/pdf,.pdf" className="hidden" onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) onUpload(file);
            e.target.value = "";
          }} />
        </label>
      </div>
    </div>
  );
}

function ExceptionSheet({ row, onClose }: { row: ExitRow; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [reason, setReason] = useState(row.exception_reason ?? "");
  const save = useMutation({
    mutationFn: () => exitApi.exception(row.id, reason.trim()),
    onSuccess: () => {
      toast.success("Exception recorded.");
      qc.invalidateQueries({ queryKey: ["exits"] });
      onClose();
    },
    onError: (error) => toast.error(errorMessage(error)),
  });
  return (
    <Sheet open onClose={onClose} title="Mark exception" description={`${row.name} · ${row.employee_number}`}
      footer={<>
        <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        <button type="button" className="btn-primary" disabled={!reason.trim() || save.isPending} onClick={() => save.mutate()}>Save</button>
      </>}>
      <label className="label" htmlFor="ex-exception">Approved exception reason</label>
      <textarea id="ex-exception" className="input" rows={4} value={reason} onChange={(e) => setReason(e.target.value)} />
    </Sheet>
  );
}

const CSS = `
.ex-page { color: rgb(var(--fg)); background: transparent; border-radius: 16px; padding: 4px 4px 12px; }
.ex-crumb { display: flex; align-items: center; gap: 6px; margin-bottom: 10px; font-size: 13px; color: rgb(var(--fg-subtle)); }
.ex-crumb a { color: rgb(var(--fg-subtle)); }
.ex-crumb span { color: rgb(var(--fg)); font-weight: 600; }
.ex-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.ex-head h1 { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.02em; color: rgb(var(--fg)); }
.ex-head p { margin: 4px 0 0; font-size: 13px; color: rgb(var(--fg-subtle)); }
.ex-actions { display: flex; gap: 8px; }
.ex-export, .ex-add, .ex-reset { border: 0; cursor: pointer; font-weight: 600; font-size: 13px; }
.ex-export, .ex-reset { background: rgb(var(--surface)); color: rgb(var(--fg)); border: 1px solid rgb(var(--line)); border-radius: 8px; padding: 8px 12px; display: inline-flex; align-items: center; gap: 6px; }
.ex-add { background: #0866e9; color: #fff; border-radius: 8px; padding: 8px 14px; display: inline-flex; align-items: center; gap: 6px; }
.ex-add:hover { background: #1769ef; }
.ex-metrics { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; margin-bottom: 14px; }
.ex-metric { text-align: left; cursor: pointer; border-radius: 12px; border: 1px solid rgb(var(--line)); border-top: 3px solid var(--ex-accent); padding: 14px 14px 12px; background: linear-gradient(180deg, var(--ex-tint), rgb(var(--surface))); transition: transform .22s ease, box-shadow .22s ease; }
.ex-metric:hover { transform: translateY(-4px); box-shadow: 0 12px 28px #102c5018; }
.ex-metric-icon { width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center; background: var(--ex-tint); color: var(--ex-accent); }
.ex-metric-label { display: block; margin-top: 10px; font-size: 12px; color: rgb(var(--fg-subtle)); }
.ex-metric strong { display: block; margin-top: 2px; font-size: 26px; line-height: 1.1; color: rgb(var(--fg)); }
.ex-filters { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-radius: 11px; padding: 12px; margin-bottom: 14px; }
.ex-search { flex: 1 1 220px; display: flex; align-items: center; gap: 8px; background: rgb(var(--muted)); border: 1px solid rgb(var(--line)); border-radius: 8px; padding: 0 10px; color: rgb(var(--fg-subtle)); }
.ex-search input, .ex-filters select { border: 0; background: transparent; height: 36px; font-size: 13px; color: rgb(var(--fg)); outline: none; }
.ex-search input { width: 100%; }
.ex-filters select { background: rgb(var(--muted)); border: 1px solid rgb(var(--line)); border-radius: 8px; padding: 0 10px; min-width: 140px; }
.ex-panel { background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-left: 3px solid #4f8df7; border-radius: 12px; margin-bottom: 14px; transition: box-shadow .22s ease; }
.ex-panel:hover { box-shadow: 0 10px 24px #102c5012; }
.ex-panel-head { display: flex; justify-content: space-between; gap: 12px; align-items: baseline; padding: 14px 16px 8px; }
.ex-panel-head h2 { margin: 0; font-size: 15px; color: rgb(var(--fg)); }
.ex-panel-head p { margin: 0; font-size: 12px; color: rgb(var(--fg-subtle)); }
.ex-table-wrap { overflow-x: auto; }
.ex-panel table { width: 100%; border-collapse: collapse; font-size: 13px; }
.ex-panel th { text-align: left; font-size: 11px; letter-spacing: .04em; text-transform: uppercase; color: rgb(var(--fg-subtle)); font-weight: 600; padding: 8px 12px; }
.ex-panel td { padding: 11px 12px; border-top: 1px solid rgb(var(--line)); color: rgb(var(--fg)); white-space: nowrap; }
.ex-panel tbody tr:hover td { background: #f1f7ff; }
.ex-panel tbody tr:hover td:first-child { background: #eaf2ff; }
.dark .ex-panel tbody tr:hover td, .dark .ex-panel tbody tr:hover td:first-child { background: rgb(var(--muted)); }
.ex-name { font-weight: 600; }
.ex-row-actions { display: flex; gap: 6px; align-items: center; }
.ex-icon-btn { width: 30px; height: 30px; display: grid; place-items: center; border: 0; border-radius: 8px; background: #eaf2ff; color: #1768df; cursor: pointer; padding: 0; }
.dark .ex-icon-btn { background: rgb(var(--muted)); color: rgb(var(--info)); }
.ex-icon-btn:hover:not(:disabled) { background: #d7e6ff; }
.dark .ex-icon-btn:hover:not(:disabled) { background: rgb(var(--line)); }
.ex-menu { position: fixed; z-index: 40; width: 188px; background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-radius: 10px; box-shadow: 0 12px 28px #102c5018; padding: 6px; }
.ex-menu button { display: block; width: 100%; text-align: left; background: none; border: 0; border-radius: 8px; padding: 8px 10px; font-size: 13px; font-weight: 600; color: rgb(var(--fg)); cursor: pointer; }
.ex-menu button:hover:not(:disabled) { background: rgb(var(--muted)); }
.ex-menu button:disabled { color: rgb(var(--fg-subtle)); cursor: not-allowed; }
.ex-empty { padding: 28px 16px; text-align: center; color: rgb(var(--fg-subtle)); }
.ex-pager { display: flex; justify-content: flex-end; align-items: center; gap: 10px; padding: 10px 14px 14px; color: rgb(var(--fg-subtle)); font-size: 12px; }
.ex-pager button { width: 28px; height: 28px; border-radius: 8px; border: 1px solid rgb(var(--line)); background: rgb(var(--surface)); color: rgb(var(--fg)); display: grid; place-items: center; cursor: pointer; }
.ex-pager button:disabled { opacity: .4; cursor: not-allowed; }
.ex-chart { display: flex; align-items: flex-end; justify-content: space-around; gap: 12px; overflow: visible; padding: 8px 18px 18px; }
.ex-col { display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 4px; width: 72px; height: 155px; overflow: visible; background: none; border: 0; cursor: pointer; }
.ex-col-count { font-size: 11px; font-weight: 700; color: rgb(var(--fg)); line-height: 1; }
.ex-bar { width: 25px; min-height: 5px; border-radius: 5px 5px 0 0; background: linear-gradient(180deg, #76baff, #2169ed); transform-origin: bottom; animation: hrbar 2.4s ease-in-out infinite alternate; }
.ex-col:hover .ex-bar, .ex-col:focus-visible .ex-bar { animation-play-state: paused; }
.ex-col-label { font-size: 11px; color: rgb(var(--fg-subtle)); }
@keyframes hrbar {
  0% { transform: scaleY(0.35); filter: brightness(0.9); }
  45% { transform: scaleY(1); filter: brightness(1.15); }
  70% { transform: scaleY(0.72); }
  100% { transform: scaleY(1); }
}
.dark .ex-metric { background: rgb(var(--surface)); }
@media (prefers-reduced-motion: reduce) { .ex-bar { animation: none; } .ex-metric { transition: none; } }
@media (max-width: 1100px) { .ex-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 720px) { .ex-metrics { grid-template-columns: 1fr; } }
`;
