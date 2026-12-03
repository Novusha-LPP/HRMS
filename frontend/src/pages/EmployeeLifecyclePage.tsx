import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, FormEvent } from "react";
import { createPortal } from "react-dom";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import {
  AlertTriangle, Award, ChevronLeft, ChevronRight, Clock, Download, Eye, MoreVertical, Pencil, Plus, Search,
  TrendingUp, UserCheck,
} from "lucide-react";
import { lifecycleApi } from "../api/lifecycle";
import type { LifecycleKind, LifecycleMilestone, LifecycleStatus } from "../api/lifecycle";
import { orgApi } from "../api/org";
import { peopleApi } from "../api/people";
import { PersonnelActionSheet } from "../components/people/PersonnelActionSheet";
import type { ActionKind } from "../lib/personnelActions";
import { Sheet } from "../components/ui/Overlay";
import { useToast, errorMessage } from "../components/ui/Toast";

const PAGE = 10;

const METRICS: {
  key: "probation_due" | "confirmation_due" | "increment_due" | "promotion_due" | "overdue";
  label: string;
  accent: string;
  tint: string;
  icon: typeof Clock;
}[] = [
  { key: "probation_due", label: "Probation Due", accent: "#2563eb", tint: "#eaf2ff", icon: Clock },
  { key: "confirmation_due", label: "Confirmation Due", accent: "#16a34a", tint: "#e9f9ef", icon: UserCheck },
  { key: "increment_due", label: "Increment Due", accent: "#dc2626", tint: "#fff0f0", icon: TrendingUp },
  { key: "promotion_due", label: "Promotion Due", accent: "#7c3aed", tint: "#f3edff", icon: Award },
  { key: "overdue", label: "Overdue", accent: "#d97706", tint: "#fff6e8", icon: AlertTriangle },
];

const EVENTS: { value: LifecycleKind; label: string }[] = [
  { value: "PROBATION", label: "Probation" },
  { value: "CONFIRMATION", label: "Confirmation" },
  { value: "INCREMENT", label: "Increment" },
  { value: "PROMOTION", label: "Promotion" },
  { value: "CONTRACT_RENEWAL", label: "Contract renewal" },
];

const STATUSES: { value: LifecycleStatus; label: string }[] = [
  { value: "UPCOMING", label: "Upcoming" },
  { value: "DUE_SOON", label: "Due soon" },
  { value: "OVERDUE", label: "Overdue" },
  { value: "COMPLETED", label: "Completed" },
  { value: "EXCEPTION", label: "Exception" },
];

const PILL: Record<LifecycleStatus, { bg: string; fg: string }> = {
  COMPLETED: { bg: "#e9f7ee", fg: "#168943" },
  DUE_SOON: { bg: "#fff2e3", fg: "#e47b11" },
  EXCEPTION: { bg: "#fff2e3", fg: "#e47b11" },
  OVERDUE: { bg: "#fff0f0", fg: "#e34a4a" },
  UPCOMING: { bg: "#eaf2ff", fg: "#1768df" },
};

const TAKE: Record<LifecycleKind, ActionKind> = {
  PROBATION: "CONFIRM",
  CONFIRMATION: "CONFIRM",
  INCREMENT: "INCREMENT",
  PROMOTION: "PROMOTION",
  CONTRACT_RENEWAL: "CONTRACT_RENEWAL",
};

const BARS: { key: keyof LifecyclePageChart; label: string; status: LifecycleStatus }[] = [
  { key: "open", label: "Upcoming", status: "UPCOMING" },
  { key: "in_progress", label: "Due Soon", status: "DUE_SOON" },
  { key: "completed", label: "Completed", status: "COMPLETED" },
  { key: "pending", label: "Exception", status: "EXCEPTION" },
  { key: "overdue", label: "Overdue", status: "OVERDUE" },
];

type LifecyclePageChart = {
  open: number; in_progress: number; completed: number; pending: number; overdue: number;
};

const eventLabel = (kind: string) => EVENTS.find((e) => e.value === kind)?.label ?? kind;
const statusLabel = (status: string) => STATUSES.find((s) => s.value === status)?.label ?? status;

export function EmployeeLifecyclePage() {
  const [params] = useSearchParams();
  const toast = useToast();
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [department, setDepartment] = useState("");
  const [kind, setKind] = useState(params.get("event") ?? "");
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [page, setPage] = useState(0);
  const [adding, setAdding] = useState(false);
  const [viewing, setViewing] = useState<LifecycleMilestone | null>(null);
  const [exceptionFor, setExceptionFor] = useState<LifecycleMilestone | null>(null);
  const [acting, setActing] = useState<{ row: LifecycleMilestone; kind: ActionKind } | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => setQ(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => { setPage(0); }, [q, department, kind, status]);

  const units = useQuery({ queryKey: ["org-units"], queryFn: () => orgApi.listOrgUnits() });
  const departments = useMemo(
    () => [...new Set((units.data ?? []).filter((u) => u.type === "DEPARTMENT" && u.status === "ACTIVE").map((u) => u.name))].sort(),
    [units.data],
  );
  const board = useQuery({
    queryKey: ["lifecycle", q, department, kind, status, page],
    queryFn: () => lifecycleApi.list({
      q: q || undefined, department: department || undefined, kind: kind || undefined,
      status: status || undefined, limit: PAGE, offset: page * PAGE,
    }),
  });

  const summary = board.data?.summary;
  const chart = summary?.chart;
  const total = board.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const maxBar = Math.max(1, ...(chart ? BARS.map((b) => chart[b.key]) : [1]));

  const download = async () => {
    try {
      await lifecycleApi.downloadCsv({
        q: q || undefined, department: department || undefined, kind: kind || undefined, status: status || undefined,
      });
    } catch (e) { toast.error("Couldn’t export", errorMessage(e)); }
  };

  const reset = () => { setSearch(""); setQ(""); setDepartment(""); setKind(""); setStatus(""); };

  return (
    <div className="lc-page">
      <style>{CSS}</style>
      <nav aria-label="Breadcrumb" className="lc-crumb">
        <Link to="/dashboard">Home</Link>
        <ChevronRight size={14} />
        <span>Employee Lifecycle</span>
      </nav>
      <header className="lc-head">
        <div>
          <h1>Employee Lifecycle</h1>
          <p>Track probation, confirmation, increment, promotion, transfer and contract dates.</p>
        </div>
        <div className="lc-actions">
          <button type="button" className="lc-export" onClick={download}><Download size={15} /> Export</button>
          <button type="button" className="lc-add" onClick={() => setAdding(true)}><Plus size={16} /> Add Milestone</button>
        </div>
      </header>

      <section className="lc-metrics" aria-label="Summary">
        {METRICS.map((card) => {
          const Icon = card.icon;
          return (
            <article key={card.key} className="lc-metric" style={{ "--lc-accent": card.accent, "--lc-tint": card.tint } as CSSProperties}>
              <span className="lc-metric-icon"><Icon size={18} /></span>
              <span className="lc-metric-label">{card.label}</span>
              <strong>{summary ? summary[card.key] : "—"}</strong>
            </article>
          );
        })}
      </section>

      <section className="lc-filters">
        <label className="lc-search">
          <Search size={15} />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search employee lifecycle..." />
        </label>
        <select aria-label="Department" value={department} onChange={(e) => setDepartment(e.target.value)}>
          <option value="">Department</option>
          {departments.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
        <select aria-label="Event type" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Event Type</option>
          {EVENTS.map((e) => <option key={e.value} value={e.value}>{e.label}</option>)}
        </select>
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">Due &amp; Overdue</option>
          {STATUSES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        <button type="button" className="lc-reset" onClick={reset}>Reset</button>
      </section>

      <section className="lc-panel" aria-labelledby="lc-records">
        <header className="lc-panel-head">
          <h2 id="lc-records">Employee Lifecycle Records</h2>
          <p>{total === 0 ? "No records" : `Showing ${page * PAGE + 1}–${Math.min(total, page * PAGE + (board.data?.items.length ?? 0))} of ${total}`}</p>
        </header>
        {board.isError ? <p className="lc-empty">{errorMessage(board.error)}</p> : (
          <div className="lc-table-wrap">
            <table>
              <thead>
                <tr>
                  {["Employee ID", "Name", "Department", "Event", "Due Date", "Days Left", "Status", "Actions"].map((h) => <th key={h}>{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {(board.data?.items ?? []).length === 0 && !board.isPending && (
                  <tr><td colSpan={8} className="lc-empty">No lifecycle records match these filters.</td></tr>
                )}
                {(board.data?.items ?? []).map((row) => {
                  const pill = PILL[row.status];
                  return (
                    <tr key={row.id}>
                      <td>{row.employee_number}</td>
                      <td className="lc-name">{row.name}</td>
                      <td>{row.department ?? "—"}</td>
                      <td>{eventLabel(row.kind)}</td>
                      <td>{format(parseISO(row.due_date), "dd MMM yyyy")}</td>
                      <td className={row.days_left < 0 ? "lc-late" : undefined}>{row.days_left}</td>
                      <td><span className="lc-pill" style={{ background: pill.bg, color: pill.fg }}>{statusLabel(row.status)}</span></td>
                      <td>
                        <RowActions
                          row={row}
                          onView={() => setViewing(row)}
                          onAct={(action) => setActing({ row, kind: action })}
                          onException={() => setExceptionFor(row)}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <footer className="lc-pager">
          <button type="button" disabled={page === 0} onClick={() => setPage((p) => p - 1)} aria-label="Previous page"><ChevronLeft size={16} /></button>
          <span>Page {Math.min(page + 1, pages)} of {pages}</span>
          <button type="button" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)} aria-label="Next page"><ChevronRight size={16} /></button>
        </footer>
      </section>

      <section className="lc-panel lc-chart-panel" aria-labelledby="lc-insights">
        <header className="lc-panel-head">
          <h2 id="lc-insights">Visual Insights</h2>
          <p>Interactive snapshot</p>
        </header>
        <div className="lc-chart" role="list">
          {BARS.map((bar) => {
            const count = chart?.[bar.key] ?? 0;
            const height = Math.max(5, Math.round((count / maxBar) * 108));
            return (
              <button
                key={bar.key}
                type="button"
                role="listitem"
                className="lc-col"
                onClick={() => setStatus(bar.status)}
              >
                <span className="lc-col-count">{count}</span>
                <span className="lc-bar" style={{ height }} />
                <span className="lc-col-label">{bar.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      {adding && <AddMilestone onClose={() => setAdding(false)} />}
      {viewing && <ViewMilestone row={viewing} onClose={() => setViewing(null)} />}
      {exceptionFor && (
        <ExceptionSheet row={exceptionFor} onClose={() => setExceptionFor(null)} onSaved={() => {
          qc.invalidateQueries({ queryKey: ["lifecycle"] });
          qc.invalidateQueries({ queryKey: ["dashboard"] });
          setExceptionFor(null);
        }} />
      )}
      <PersonnelActionSheet
        subject={acting ? {
          id: acting.row.employment_id,
          name: acting.row.name,
          state: acting.row.employment_state,
          hireDate: acting.row.hire_date,
          legalEntityId: acting.row.legal_entity_id,
          jobId: acting.row.job_id ?? undefined,
          designation: acting.row.designation ?? undefined,
          gradeId: acting.row.grade_id ?? undefined,
          grade: acting.row.grade ?? undefined,
          positionId: acting.row.position_id ?? undefined,
          positionTitle: acting.row.position_title ?? undefined,
          managerEmploymentId: acting.row.manager_employment_id ?? undefined,
        } : null}
        kind={acting ? acting.kind : null}
        onClose={() => setActing(null)}
      />
    </div>
  );
}

function RowActions({ row, onView, onAct, onException }: {
  row: LifecycleMilestone;
  onView: () => void;
  onAct: (kind: ActionKind) => void;
  onException: () => void;
}) {
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [box, setBox] = useState({ top: 0, left: 0 });
  const closed = row.status === "COMPLETED" || row.employment_state === "SEPARATED";
  const canExtend = row.employment_state === "PROBATION";
  const onNotice = row.employment_state === "ACTIVE" || row.employment_state === "PROBATION" || row.employment_state === "ON_HOLD";
  const endKind: ActionKind = onNotice ? "PLACE_ON_NOTICE" : "SEPARATION";

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") close(); };
    const onDown = (event: MouseEvent) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (buttonRef.current?.contains(target)) return;
      if (target instanceof Element && target.closest(".lc-menu")) return;
      close();
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", close);
    window.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", close);
      window.removeEventListener("scroll", close, true);
    };
  }, [open]);

  const choose = (run: () => void) => { setOpen(false); run(); };
  return (
    <div className="lc-row-actions">
      <button type="button" className="lc-icon-btn" aria-label="View" title="View" onClick={onView}><Eye size={16} /></button>
      <button type="button" className="lc-icon-btn" aria-label="Take action" title="Take action" disabled={closed} onClick={() => onAct(TAKE[row.kind])}><Pencil size={16} /></button>
      <button type="button" className="lc-icon-btn" ref={buttonRef} aria-label="More actions" aria-expanded={open} title="More" onClick={() => {
        const rect = buttonRef.current?.getBoundingClientRect();
        if (rect) setBox({ top: rect.bottom + 6, left: Math.max(8, rect.right - 188) });
        setOpen((value) => !value);
      }}><MoreVertical size={16} /></button>
      {open && createPortal(
        <div className="lc-menu" style={{ top: box.top, left: box.left }} role="menu">
          <button type="button" role="menuitem" disabled={!canExtend} onClick={() => choose(() => onAct("EXTEND_PROBATION"))}>Extend Probation</button>
          <button type="button" role="menuitem" disabled={row.employment_state === "SEPARATED"} onClick={() => choose(() => onAct(endKind))}>End Employment</button>
          <button type="button" role="menuitem" disabled={row.status === "COMPLETED" || row.status === "EXCEPTION"} onClick={() => choose(() => onException())}>Mark Exception</button>
        </div>,
        document.body,
      )}
    </div>
  );
}

function AddMilestone({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const people = useQuery({ queryKey: ["employees"], queryFn: () => peopleApi.listAllEmployees(), enabled: true });
  const [employmentId, setEmploymentId] = useState("");
  const [kind, setKind] = useState<LifecycleKind>("PROBATION");
  const [due, setDue] = useState("");
  const save = useMutation({
    mutationFn: () => lifecycleApi.create({ employment_id: employmentId, kind, due_date: due }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["lifecycle"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast.success("Milestone added");
      onClose();
    },
    onError: (e) => toast.error("Couldn’t add the milestone", errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (employmentId && due) save.mutate();
  };
  const choices = (people.data ?? []).filter((p) => p.employment_state !== "SEPARATED");
  return (
    <Sheet open onClose={onClose} title="Add milestone" description="Track a probation, confirmation, increment, promotion or contract date."
      footer={<>
        <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        <button className="btn-primary" type="submit" form="lc-add" disabled={!employmentId || !due || save.isPending}>{save.isPending ? "Saving…" : "Add milestone"}</button>
      </>}>
      <form id="lc-add" className="space-y-4" onSubmit={submit}>
        <div>
          <label className="label" htmlFor="lc-emp">Employee</label>
          <select id="lc-emp" className="input" value={employmentId} onChange={(e) => setEmploymentId(e.target.value)}>
            <option value="">Choose…</option>
            {choices.map((p) => <option key={p.id} value={p.id}>{p.full_name ?? p.employee_number} · {p.employee_number}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="lc-kind">Event</label>
          <select id="lc-kind" className="input" value={kind} onChange={(e) => setKind(e.target.value as LifecycleKind)}>
            {EVENTS.map((event) => <option key={event.value} value={event.value}>{event.label}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="lc-due">Due date</label>
          <input id="lc-due" type="date" className="input" value={due} onChange={(e) => setDue(e.target.value)} />
        </div>
      </form>
    </Sheet>
  );
}

function ViewMilestone({ row, onClose }: { row: LifecycleMilestone; onClose: () => void }) {
  const pill = PILL[row.status];
  return (
    <Sheet open onClose={onClose} title={row.name} description={eventLabel(row.kind)}
      footer={<button type="button" className="btn-secondary" onClick={onClose}>Close</button>}>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-[13px]">
        <dt className="text-fg-subtle">Employee ID</dt><dd>{row.employee_number}</dd>
        <dt className="text-fg-subtle">Department</dt><dd>{row.department ?? "—"}</dd>
        <dt className="text-fg-subtle">Due date</dt><dd>{format(parseISO(row.due_date), "dd MMM yyyy")}</dd>
        <dt className="text-fg-subtle">Days left</dt><dd>{row.days_left}</dd>
        <dt className="text-fg-subtle">Status</dt><dd><span className="lc-pill" style={{ background: pill.bg, color: pill.fg }}>{statusLabel(row.status)}</span></dd>
        <dt className="text-fg-subtle">Owner</dt><dd>{row.owner_name ?? "—"}</dd>
        {row.exception_reason && <><dt className="text-fg-subtle">Exception</dt><dd>{row.exception_reason}</dd></>}
      </dl>
    </Sheet>
  );
}

function ExceptionSheet({ row, onClose, onSaved }: { row: LifecycleMilestone; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () => lifecycleApi.exception(row.id, reason.trim()),
    onSuccess: () => { toast.success("Marked as an exception", row.name); onSaved(); },
    onError: (e) => toast.error("Couldn’t mark the exception", errorMessage(e)),
  });
  return (
    <Sheet open onClose={onClose} title="Mark exception" description={`${row.name} · ${eventLabel(row.kind)}`}
      footer={<>
        <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        <button className="btn-primary" type="submit" form="lc-ex" disabled={reason.trim().length < 3 || save.isPending}>{save.isPending ? "Saving…" : "Mark exception"}</button>
      </>}>
      <form id="lc-ex" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <label className="label" htmlFor="lc-reason">Why is this an exception?</label>
        <textarea id="lc-reason" className="input min-h-24" maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </form>
    </Sheet>
  );
}

const CSS = `
.lc-page { color: rgb(var(--fg)); background: transparent; border-radius: 16px; padding: 4px 4px 12px; }
.lc-crumb { display: flex; align-items: center; gap: 6px; margin-bottom: 10px; font-size: 13px; color: rgb(var(--fg-subtle)); }
.lc-crumb a { color: rgb(var(--fg-subtle)); }
.lc-crumb span { color: rgb(var(--fg)); font-weight: 600; }
.lc-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.lc-head h1 { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.02em; color: rgb(var(--fg)); }
.lc-head p { margin: 4px 0 0; font-size: 13px; color: rgb(var(--fg-subtle)); }
.lc-actions { display: flex; gap: 8px; }
.lc-export, .lc-add, .lc-reset { border: 0; cursor: pointer; font-weight: 600; font-size: 13px; }
.lc-export, .lc-reset { background: rgb(var(--surface)); color: rgb(var(--fg)); border: 1px solid rgb(var(--line)); border-radius: 8px; padding: 8px 12px; display: inline-flex; align-items: center; gap: 6px; }
.lc-add { background: #0866e9; color: #fff; border-radius: 8px; padding: 8px 14px; display: inline-flex; align-items: center; gap: 6px; }
.lc-add:hover { background: #1769ef; }
.lc-metrics { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; margin-bottom: 14px; }
.lc-metric { border-radius: 12px; border: 1px solid rgb(var(--line)); border-top: 3px solid var(--lc-accent); padding: 14px 14px 12px; background: linear-gradient(180deg, var(--lc-tint), rgb(var(--surface))); transition: transform .22s ease, box-shadow .22s ease; }
.lc-metric:hover { transform: translateY(-4px); box-shadow: 0 12px 28px #102c5018; }
.lc-metric-icon { width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center; background: var(--lc-tint); color: var(--lc-accent); }
.lc-metric-label { display: block; margin-top: 10px; font-size: 12px; color: rgb(var(--fg-subtle)); }
.lc-metric strong { display: block; margin-top: 2px; font-size: 26px; line-height: 1.1; color: rgb(var(--fg)); }
.lc-filters { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-radius: 11px; padding: 12px; margin-bottom: 14px; }
.lc-search { flex: 1 1 220px; display: flex; align-items: center; gap: 8px; background: rgb(var(--muted)); border: 1px solid rgb(var(--line)); border-radius: 8px; padding: 0 10px; color: rgb(var(--fg-subtle)); }
.lc-search input, .lc-filters select { border: 0; background: transparent; height: 36px; font-size: 13px; color: rgb(var(--fg)); outline: none; }
.lc-search input { width: 100%; }
.lc-filters select { background: rgb(var(--muted)); border: 1px solid rgb(var(--line)); border-radius: 8px; padding: 0 10px; min-width: 140px; }
.lc-panel { background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-left: 3px solid #4f8df7; border-radius: 12px; margin-bottom: 14px; transition: box-shadow .22s ease; }
.lc-panel:hover { box-shadow: 0 10px 24px #102c5012; }
.lc-panel-head { display: flex; justify-content: space-between; gap: 12px; align-items: baseline; padding: 14px 16px 8px; }
.lc-panel-head h2 { margin: 0; font-size: 15px; color: rgb(var(--fg)); }
.lc-panel-head p { margin: 0; font-size: 12px; color: rgb(var(--fg-subtle)); }
.lc-table-wrap { overflow-x: auto; }
.lc-panel table { width: 100%; border-collapse: collapse; font-size: 13px; }
.lc-panel th { text-align: left; font-size: 11px; letter-spacing: .04em; text-transform: uppercase; color: rgb(var(--fg-subtle)); font-weight: 600; padding: 8px 12px; }
.lc-panel td { padding: 11px 12px; border-top: 1px solid rgb(var(--line)); color: rgb(var(--fg)); white-space: nowrap; }
.lc-panel tbody tr:hover td { background: #f1f7ff; }
.lc-panel tbody tr:hover td:first-child { background: #eaf2ff; }
.dark .lc-panel tbody tr:hover td, .dark .lc-panel tbody tr:hover td:first-child { background: rgb(var(--muted)); }
.lc-name { font-weight: 600; }
.lc-late { color: rgb(var(--danger)); font-weight: 700; }
.lc-pill { display: inline-flex; border-radius: 999px; padding: 3px 9px; font-size: 12px; font-weight: 700; }
.lc-row-actions { display: flex; gap: 6px; align-items: center; }
.lc-icon-btn { width: 30px; height: 30px; display: grid; place-items: center; border: 0; border-radius: 8px; background: #eaf2ff; color: #1768df; cursor: pointer; padding: 0; }
.dark .lc-icon-btn { background: rgb(var(--muted)); color: rgb(var(--info)); }
.lc-icon-btn:hover:not(:disabled) { background: #d7e6ff; }
.dark .lc-icon-btn:hover:not(:disabled) { background: rgb(var(--line)); }
.lc-icon-btn:disabled { background: rgb(var(--muted)); color: rgb(var(--fg-subtle)); cursor: not-allowed; }
.lc-menu { position: fixed; z-index: 40; width: 188px; background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-radius: 10px; box-shadow: 0 12px 28px #102c5018; padding: 6px; }
.lc-menu button { display: block; width: 100%; text-align: left; background: none; border: 0; border-radius: 8px; padding: 8px 10px; font-size: 13px; font-weight: 600; color: rgb(var(--fg)); cursor: pointer; }
.lc-menu button:hover:not(:disabled) { background: rgb(var(--muted)); }
.lc-menu button:disabled { color: rgb(var(--fg-subtle)); cursor: not-allowed; }
.lc-empty { padding: 28px 16px; text-align: center; color: rgb(var(--fg-subtle)); }
.lc-pager { display: flex; justify-content: flex-end; align-items: center; gap: 10px; padding: 10px 14px 14px; color: rgb(var(--fg-subtle)); font-size: 12px; }
.lc-pager button { width: 28px; height: 28px; border-radius: 8px; border: 1px solid rgb(var(--line)); background: rgb(var(--surface)); color: rgb(var(--fg)); display: grid; place-items: center; cursor: pointer; }
.lc-pager button:disabled { opacity: .4; cursor: not-allowed; }
.lc-chart { display: flex; align-items: flex-end; justify-content: space-around; gap: 12px; overflow: visible; padding: 8px 18px 18px; }
.lc-col { display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 4px; width: 72px; height: 155px; overflow: visible; background: none; border: 0; cursor: pointer; }
.lc-col-count { font-size: 11px; font-weight: 700; color: rgb(var(--fg)); line-height: 1; }
.lc-bar { width: 25px; min-height: 5px; border-radius: 5px 5px 0 0; background: linear-gradient(180deg, #76baff, #2169ed); transform-origin: bottom; animation: hrbar 2.4s ease-in-out infinite alternate; }
.lc-col:hover .lc-bar, .lc-col:focus-visible .lc-bar { animation-play-state: paused; }
.lc-col-label { font-size: 11px; color: rgb(var(--fg-subtle)); }
@keyframes hrbar {
  0% { transform: scaleY(0.35); filter: brightness(0.9); }
  45% { transform: scaleY(1); filter: brightness(1.15); }
  70% { transform: scaleY(0.72); }
  100% { transform: scaleY(1); }
}
.dark .lc-metric { background: rgb(var(--surface)); }
@media (prefers-reduced-motion: reduce) { .lc-bar { animation: none; } .lc-metric { transition: none; } }
@media (max-width: 1100px) { .lc-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 720px) { .lc-metrics { grid-template-columns: 1fr; } }
`;
