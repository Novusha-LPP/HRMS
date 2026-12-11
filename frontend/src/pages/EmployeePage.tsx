import { findPossibleDuplicates } from "../lib/rejoin";
import { useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { differenceInMonths, format } from "date-fns";
import { formatDateOnly } from "../lib/dates";
import {
  Download, Plus, Search, X, ArrowUpDown, ArrowUp, ArrowDown, ChevronLeft, ChevronRight, Users,
  Mail, MapPin, Briefcase, Building2, CalendarDays, Hash, UserRound, SearchX, ArrowLeftRight,
  Landmark, Cake, Shield, ChevronDown, Layers, Armchair, KeyRound, IndianRupee, Upload, Eye, Pencil, MoreHorizontal,
} from "lucide-react";
import { peopleApi, personnelActionsApi } from "../api/people";
import { integrationsApi } from "../api/integrations";
import type { Employment } from "../api/people";
import { orgApi } from "../api/org";
import { EmployeeWorkflowSection } from "../components/approvals/EmployeeWorkflowSection";
import { onboardingApi } from "../api/onboarding";
import { useAuth } from "../context/AuthContext";
import { PageHeader } from "../components/ui/PageHeader";
import { Tabs } from "../components/ui/Tabs";
import { Avatar } from "../components/ui/Avatar";
import { StatusBadge } from "../components/ui/StatusBadge";
import { Sheet } from "../components/ui/Overlay";
import { AttendanceRegister } from "../components/attendance/AttendanceRegister";
import { EmptyState, Notice, Skeleton } from "../components/ui/Feedback";
import { ProfilePhotoControl } from "../components/ui/ProfilePhotoControl";
import { useToast, errorMessage } from "../components/ui/Toast";
import { KycSection } from "../components/kyc/KycSection";
import { PlacementFields } from "../components/people/PlacementFields";
import { PersonnelActionSheet } from "../components/people/PersonnelActionSheet";
import { ACTION_META, actionsFor } from "../lib/personnelActions";
import type { ActionKind } from "../lib/personnelActions";
import { PersonnelHistory } from "../components/people/PersonnelHistory";
import { PriorServiceSection } from "../components/people/PriorServiceSection";
import { MoveCompanySheet } from "../components/people/MoveCompanySheet";
import { SignInSlipsSheet } from "../components/people/SignInSlips";
import type { SlipEmployee } from "../components/people/SignInSlips";
import { usePopover } from "../components/ui/Popover";
import { AccessSection } from "../components/users/AccessPanel";
import { payrollApi } from "../api/payroll";
import { EmployeeSalarySection } from "../components/payroll/EmployeeSalarySection";
import { DocumentsSection, LifecycleSection, PersonalContactSection, SalarySection } from "../components/people/EmployeeRecordSections";
import { kycApi } from "../api/kyc";
import { inr } from "../lib/money";

interface Row {
  id: string;
  personId?: string;
  employeeNumber: string;
  name: string;
  email?: string;
  role?: string;
  company?: string;
  department?: string;
  team?: string;
  designation?: string;
  location?: string;
  hireDate: string;
  separationDate?: string;
  dateOfBirth?: string;
  gender?: string;
  type?: string;
  state: string;
  manager?: string;
  stage?: string;
  grade?: string;
  positionTitle?: string;
  // Raw ids for the transfer and personnel-action forms.
  legalEntityId?: string;
  orgUnitId?: string;
  jobId?: string;
  gradeId?: string;
  positionId?: string;
  locationId?: string;
  managerEmploymentId?: string;
}

type StatusTab = "ALL" | "ACTIVE" | "PROBATION" | "ON_NOTICE" | "INACTIVE";
type MasterStatus = "ALL" | "ACTIVE" | "ON_NOTICE" | "PROBATION" | "CONTRACT" | "EXITED";
type SortKey = "name" | "hireDate";

// The API's state is NOTICE; the tab is called ON_NOTICE.
const bucket = (s: string): StatusTab =>
  s === "NOTICE" || s === "ON_NOTICE" ? "ON_NOTICE" : s === "ACTIVE" || s === "PROBATION" ? s : "INACTIVE";

function tenure(hireDate: string) {
  const m = Math.max(differenceInMonths(new Date(), new Date(hireDate)), 0);
  const y = Math.floor(m / 12);
  return y ? `${y}y ${m % 12}m` : `${m}m`;
}

function toRow(e: Employment, name: string, company?: string, dob?: string | null, gender?: string | null): Row {
  return {
    id: e.id,
    personId: e.person_id,
    company,
    employeeNumber: e.employee_number,
    name,
    email: e.email ?? undefined,
    role: e.role ?? undefined,
    hireDate: e.hire_date,
    separationDate: e.separation_date ?? undefined,
    type: e.service_stage ?? undefined,
    dateOfBirth: dob ?? e.date_of_birth ?? undefined,
    gender: gender ?? e.gender ?? undefined,
    state: e.employment_state,
    stage: e.service_stage ?? undefined,
    department: e.department ?? undefined,
    team: e.team_name ?? undefined,
    designation: e.designation ?? undefined,
    grade: e.grade ?? undefined,
    positionTitle: e.position_title ?? undefined,
    location: e.location ?? undefined,
    manager: e.manager_name ?? undefined,
    legalEntityId: e.legal_entity_id,
    orgUnitId: e.org_unit_id ?? undefined,
    jobId: e.job_id ?? undefined,
    gradeId: e.grade_id ?? undefined,
    positionId: e.position_id ?? undefined,
    locationId: e.location_id ?? undefined,
    managerEmploymentId: e.manager_employment_id ?? undefined,
  };
}

function downloadCsv(rows: Row[]) {
  const cols: [string, (r: Row) => string][] = [
    ["Employee ID", (r) => r.employeeNumber],
    ["Name", (r) => r.name],
    ["Email", (r) => r.email ?? ""],
    ["Role", (r) => r.role ?? ""],
    ["Company", (r) => r.company ?? ""],
    ["Department", (r) => r.department ?? ""],
    ["Team", (r) => r.team ?? ""],
    ["Designation", (r) => r.designation ?? ""],
    ["Location", (r) => r.location ?? ""],
    ["Date of joining", (r) => r.hireDate],
    ["Type", (r) => r.type ?? ""],
    ["Status", (r) => r.state],
  ];
  const esc = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);
  const csv = [cols.map(([h]) => h), ...rows.map((r) => cols.map(([, f]) => esc(f(r))))].map((l) => l.join(",")).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = `employees-${format(new Date(), "yyyy-MM-dd")}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function EmployeePage() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const toast = useToast();
  const [status, setStatus] = useState<MasterStatus>("ALL");
  const [moreId, setMoreId] = useState<string | null>(null);
  // Deep links (?company=… from the dashboard, ?new=1 from a quick action) seed the initial state once.
  const [company, setCompany] = useState(() => params.get("company") ?? "");
  const [dept, setDept] = useState("");
  const [type, setType] = useState("");
  const [sort, setSort] = useState<{ key: SortKey; dir: "asc" | "desc" }>({ key: "name", dir: "asc" });
  const [perPage, setPerPage] = useState(10);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // The open detail panel is either a row the user clicked, or the one a deep link (?id=…) points at.
  const [picked, setPicked] = useState<Row | null>(null);
  const linkedId = params.get("id") ?? "";
  const canPlace = !!user && (user.permissions.includes("people.write") || user.permissions.includes("*"));
  // Same bar Organization → Users & access uses: iam.read to see a login, iam.write to change it
  // (AccessSection checks the write bar itself — this just decides whether the tab shows at all).
  const canViewAccess = !!user && (user.permissions.includes("iam.read") || user.permissions.includes("*"));
  const canManageAccess = !!user && (user.permissions.includes("iam.write") || user.permissions.includes("*"));
  const canReadPayroll = !!user && (user.permissions.includes("payroll.read") || user.permissions.includes("*"));
  const canWritePayroll = !!user && (user.permissions.includes("payroll.write") || user.permissions.includes("*"));
  const [adding, setAdding] = useState(() => params.get("new") === "1" && canPlace);
  const closeAdding = () => {
    setAdding(false);
    if (params.get("new")) {
      const next = new URLSearchParams(params);
      next.delete("new");
      setParams(next, { replace: true });
    }
  };
  const [transferring, setTransferring] = useState<Row | null>(null);
  const [movingCompany, setMovingCompany] = useState<Row | null>(null);
  const [acting, setActing] = useState<{ row: Row; kind: ActionKind } | null>(null);
  const [slipsFor, setSlipsFor] = useState<SlipEmployee[] | null>(null);

  const search = params.get("q") ?? "";
  const setSearch = (v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set("q", v); else next.delete("q");
    setParams(next, { replace: true });
  };

  const filterKey = `${status}|${company}|${dept}|${type}|${search}|${perPage}`;
  const [pageState, setPageState] = useState({ n: 1, key: filterKey });
  const page = pageState.key === filterKey ? pageState.n : 1;
  const setPage = (n: number) => setPageState({ n, key: filterKey });

  const emps = useQuery({ queryKey: ["employees"], queryFn: () => peopleApi.listAllEmployees() });
  const persons = useQuery({ queryKey: ["persons"], queryFn: () => peopleApi.listAllPersons(), enabled: !!emps.data?.length });

  const rows = useMemo<Row[]>(() => {
    const byId = new Map((persons.data ?? []).map((p) => [p.id, p]));
    // Resolved from the signed-in user's companies so it shows even for people not yet placed in a department.
    const companyById = new Map((user?.legalEntities ?? []).map((l) => [l.id, l.name]));
    return (emps.data ?? []).map((e) => {
      const p = byId.get(e.person_id);
      const name = p
        ? `${p.preferred_name || p.legal_first_name} ${p.legal_last_name}`
        : (e.full_name || e.employee_number);
      return toRow(
        e,
        name,
        companyById.get(e.legal_entity_id) ?? e.legal_entity_name ?? undefined,
        p?.date_of_birth ?? e.date_of_birth,
        p?.gender ?? e.gender,
      );
    });
  }, [emps.data, persons.data, user?.legalEntities]);

  const counts = useMemo(() => {
    const c: Record<StatusTab, number> = { ALL: rows.length, ACTIVE: 0, PROBATION: 0, ON_NOTICE: 0, INACTIVE: 0 };
    for (const r of rows) c[bucket(r.state)]++;
    return c;
  }, [rows]);

  // Derived during render — no effect, so a background refresh of the list can't re-open anything.
  // (An effect keyed on `rows` used to re-open the "Add employee" dialog every time the list
  // refreshed — right after adding an employee — and re-open the detail panel after it was closed.)
  const linked = useMemo(
    () => (linkedId ? rows.find((r) => r.id === linkedId || r.employeeNumber === linkedId) ?? null : null),
    [linkedId, rows],
  );
  const detail = picked ?? linked;
  const setDetail = (row: Row | null) => {
    setPicked(row);
    if (!row && linkedId) { // closing a deep-linked panel also drops the link, or it would reopen
      const next = new URLSearchParams(params);
      next.delete("id");
      setParams(next, { replace: true });
    }
  };

  const companies = useMemo(() => [...new Set(rows.map((r) => r.company).filter(Boolean))].sort() as string[], [rows]);
  const departments = useMemo(() => [...new Set(rows.map((r) => r.department).filter(Boolean))].sort() as string[], [rows]);
  const types = useMemo(() => [...new Set(rows.map((r) => r.type).filter(Boolean))].sort() as string[], [rows]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const matchesStatus = (r: Row) => {
      if (status === "ALL") return true;
      if (status === "CONTRACT") return (r.stage ?? "").toUpperCase().includes("CONTRACT");
      if (status === "EXITED") return r.state === "SEPARATED";
      return bucket(r.state) === status;
    };
    const out = rows.filter((r) =>
      matchesStatus(r) &&
      (!company || r.company === company) &&
      (!dept || r.department === dept) &&
      (!type || r.type === type) &&
      (!q || [r.name, r.employeeNumber, r.email, r.role, r.designation, r.company].some((v) => v?.toLowerCase().includes(q))),
    );
    out.sort((a, b) => {
      const cmp = sort.key === "name" ? a.name.localeCompare(b.name) : a.hireDate.localeCompare(b.hireDate);
      return sort.dir === "asc" ? cmp : -cmp;
    });
    return out;
  }, [rows, status, company, dept, type, search, sort]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / perPage));
  const current = Math.min(page, totalPages);
  const pageRows = filtered.slice((current - 1) * perPage, current * perPage);
  const hasFilters = !!(company || dept || type || search || status !== "ALL");
  const allOnPage = pageRows.length > 0 && pageRows.every((r) => selected.has(r.id));

  const resetFilters = () => { setStatus("ALL"); setCompany(""); setDept(""); setType(""); setSearch(""); };
  const thisMonth = (iso?: string) => {
    if (!iso) return false;
    const d = new Date(iso.includes("T") ? iso : `${iso}T00:00:00`);
    const now = new Date();
    return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth();
  };
  const metrics = {
    total: rows.length,
    joiners: rows.filter((r) => thisMonth(r.hireDate) && r.state !== "SEPARATED").length,
    exits: rows.filter((r) => thisMonth(r.separationDate)).length,
    probation: rows.filter((r) => r.state === "PROBATION").length,
    contract: rows.filter((r) => (r.stage ?? "").toUpperCase().includes("CONTRACT")).length,
  };
  const summary = [
    { label: "Active", n: counts.ACTIVE, color: "rgb(var(--success))" },
    { label: "On notice", n: counts.ON_NOTICE, color: "rgb(var(--warning))" },
    { label: "On hold", n: rows.filter((r) => r.state === "ON_HOLD").length, color: "rgb(var(--info))" },
    { label: "Exited", n: rows.filter((r) => r.state === "SEPARATED").length, color: "rgb(var(--fg-subtle))" },
  ];
  const summaryTotal = summary.reduce((s, p) => s + p.n, 0) || 1;
  let sweep = 0;
  const donut = summary.map((p) => {
    const start = sweep;
    sweep += (p.n / summaryTotal) * 360;
    return `${p.color} ${start}deg ${sweep}deg`;
  }).join(", ");
  const headcount = departments
    .map((name) => ({ name, n: rows.filter((r) => r.department === name && r.state !== "SEPARATED").length }))
    .sort((a, b) => b.n - a.n);
  const headMax = Math.max(1, ...headcount.map((d) => d.n));
  const toggleSort = (key: SortKey) =>
    setSort((s) => (s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: key === "hireDate" ? "desc" : "asc" }));
  const toggleRow = (id: string) =>
    setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const togglePage = () =>
    setSelected((s) => {
      const n = new Set(s);
      for (const r of pageRows) { if (allOnPage) n.delete(r.id); else n.add(r.id); }
      return n;
    });

  const sortIcon = (k: SortKey) =>
    sort.key !== k ? <ArrowUpDown size={12} className="opacity-50" /> : sort.dir === "asc" ? <ArrowUp size={12} /> : <ArrowDown size={12} />;

  return (
    <>
      <PageHeader
        title="Employee Master"
        description="Central employee record from joining through exit."
        actions={
          <>
            <button
              className="btn-secondary"
              onClick={() => toast.info("Bulk import isn’t available", "Add employees one at a time with Add employee.")}
            >
              <Upload size={15} /> Import
            </button>
            <button className="btn-secondary" onClick={() => downloadCsv(filtered)} disabled={!filtered.length}>
              <Download size={15} /> Export (CSV)
            </button>
            {canPlace && (
              <button className="btn-primary" onClick={() => setAdding(true)}>
                <Plus size={15} /> Add employee
              </button>
            )}
          </>
        }
      />

      <div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        {[
          ["Total employees", metrics.total],
          ["New joiners (this month)", metrics.joiners],
          ["Exits (this month)", metrics.exits],
          ["On probation", metrics.probation],
          ["Contract employees", metrics.contract],
        ].map(([label, value]) => (
          <article key={String(label)} className="card border-t-[3px] border-t-brand-500 px-4 py-3">
            <p className="text-[11px] font-medium uppercase tracking-wide text-fg-subtle">{label}</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums text-fg">{emps.isPending ? "—" : value}</p>
          </article>
        ))}
      </div>

      {emps.isError && (
        <div className="mb-4">
          <Notice
            title="Couldn’t load employees"
            action={<button className="btn-secondary btn-sm shrink-0" onClick={() => emps.refetch()}>Retry</button>}
          >
            The employee API isn’t responding, so no records can be shown right now.
          </Notice>
        </div>
      )}

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_280px]">
      <div className="card overflow-hidden">
        <div className="flex flex-col gap-2 border-b border-line px-5 py-3 sm:flex-row sm:items-center">
          <div className="relative flex-1 sm:max-w-xs">
            <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-subtle" />
            <input
              className="input pl-9"
              placeholder="Search name, ID or email"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              aria-label="Search employees"
            />
          </div>
          {companies.length > 1 && (
            <select className="input sm:w-56" value={company} onChange={(e) => setCompany(e.target.value)} aria-label="Company">
              <option value="">All companies</option>
              {companies.map((c) => <option key={c}>{c}</option>)}
            </select>
          )}
          {departments.length > 0 && (
            <select className="input sm:w-44" value={dept} onChange={(e) => setDept(e.target.value)} aria-label="Department">
              <option value="">All departments</option>
              {departments.map((d) => <option key={d}>{d}</option>)}
            </select>
          )}
          {types.length > 0 && (
            <select className="input sm:w-40" value={type} onChange={(e) => setType(e.target.value)} aria-label="Employment type">
              <option value="">All types</option>
              {types.map((t) => <option key={t}>{t}</option>)}
            </select>
          )}
          <select className="input sm:w-40" value={status} onChange={(e) => setStatus(e.target.value as MasterStatus)} aria-label="Status">
            <option value="ALL">All statuses</option>
            <option value="ACTIVE">Active</option>
            <option value="ON_NOTICE">On notice</option>
            <option value="PROBATION">On probation</option>
            <option value="CONTRACT">Contract</option>
            <option value="EXITED">Exited</option>
          </select>
          {hasFilters && (
            <button className="btn-ghost btn-sm" onClick={resetFilters}><X size={13} /> Reset</button>
          )}
          <span className="text-xs text-fg-subtle sm:ml-auto">{filtered.length} {filtered.length === 1 ? "person" : "people"}</span>
        </div>

        {selected.size > 0 && (
          <div className="flex items-center gap-3 border-b border-line bg-brand-500/[0.06] px-5 py-2 text-[13px] animate-fade-in">
            <span className="font-medium text-fg">{selected.size} selected</span>
            <button className="btn-secondary btn-sm" onClick={() => downloadCsv(rows.filter((r) => selected.has(r.id)))}>
              <Download size={13} /> Export selected
            </button>
            {canManageAccess && (
              <button className="btn-secondary btn-sm" onClick={() => setSlipsFor(rows.filter((r) => selected.has(r.id)).map((r) => ({ id: r.id, name: r.name, employeeNumber: r.employeeNumber })))}>
                <KeyRound size={13} /> Sign-in slips
              </button>
            )}
            <button className="btn-ghost btn-sm" onClick={() => setSelected(new Set())}>Clear selection</button>
          </div>
        )}

        {emps.isPending ? (
          <div className="space-y-3 p-5">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="flex items-center gap-3">
                <Skeleton className="h-8 w-8 rounded-full" />
                <Skeleton className="h-4 flex-1" />
                <Skeleton className="hidden h-4 w-32 sm:block" />
              </div>
            ))}
          </div>
        ) : rows.length === 0 ? (
          <EmptyState
            icon={Users}
            title="No employees yet"
            description="Add your first employee to start tracking attendance, leave and onboarding."
            action={canPlace ? <button className="btn-primary" onClick={() => setAdding(true)}><Plus size={15} /> Add employee</button> : undefined}
          />
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={SearchX}
            title="No matching employees"
            description="Try a different search term or clear the filters."
            action={<button className="btn-secondary" onClick={resetFilters}>Clear filters</button>}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead>
                <tr>
                  <th className="w-10"><input type="checkbox" className="checkbox" checked={allOnPage} onChange={togglePage} aria-label="Select page" /></th>
                  <th>
                    <button className="inline-flex items-center gap-1.5 hover:text-fg" onClick={() => toggleSort("name")}>Employee {sortIcon("name")}</button>
                  </th>
                  {companies.length > 1 && <th className="hidden lg:table-cell">Company</th>}
                  <th className="hidden md:table-cell">Department</th>
                  <th className="hidden lg:table-cell">Designation</th>
                  <th>
                    <button className="inline-flex items-center gap-1.5 hover:text-fg" onClick={() => toggleSort("hireDate")}>Joined {sortIcon("hireDate")}</button>
                  </th>
                  {types.length > 0 && <th className="hidden xl:table-cell">Type</th>}
                  <th>Status</th>
                  <th className="w-28">Actions</th>
                </tr>
              </thead>
              <tbody>
                {pageRows.map((r) => (
                  <tr key={r.id} onClick={() => setDetail(r)} className={`group cursor-pointer ${selected.has(r.id) ? "bg-brand-500/[0.04]" : ""}`}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" className="checkbox" checked={selected.has(r.id)} onChange={() => toggleRow(r.id)} aria-label={`Select ${r.name}`} />
                    </td>
                    <td>
                      <div className="flex items-center gap-3">
                        <Avatar name={r.name} size="md" employmentId={r.id} />
                        <div className="min-w-0 leading-tight">
                          <button
                            className="truncate font-medium text-fg hover:underline"
                            onClick={(e) => { e.stopPropagation(); setDetail(r); }}
                          >
                            {r.name}
                          </button>
                          <p className="truncate font-mono text-[11px] text-fg-subtle">{r.employeeNumber}</p>
                        </div>
                      </div>
                    </td>
                    {companies.length > 1 && <td className="hidden max-w-[14rem] truncate lg:table-cell" title={r.company}>{r.company ?? "—"}</td>}
                    <td className="hidden md:table-cell">
                      {r.department ?? (r.legalEntityId !== undefined
                        ? <span className="text-warning">Not placed</span>
                        : "—")}
                      {r.team && <p className="text-xs text-fg-subtle">Team: {r.team}</p>}
                    </td>
                    <td className="hidden lg:table-cell">{r.designation ?? "—"}</td>
                    <td className="whitespace-nowrap tabular-nums">{format(new Date(r.hireDate), "d MMM yyyy")}</td>
                    {types.length > 0 && <td className="hidden xl:table-cell">{r.type ?? "—"}</td>}
                    <td><StatusBadge status={r.state} /></td>
                    <td onClick={(e) => e.stopPropagation()}>
                      <div className="flex items-center gap-0.5">
                        <button type="button" className="btn-icon" aria-label={`View ${r.name}`} onClick={() => setDetail(r)}><Eye size={14} /></button>
                        <button type="button" className="btn-icon" aria-label={`Edit ${r.name}`} onClick={() => setDetail(r)}><Pencil size={14} /></button>
                        <div className="relative">
                          <button type="button" className="btn-icon" aria-label={`More actions for ${r.name}`} onClick={() => setMoreId((id) => id === r.id ? null : r.id)}>
                            <MoreHorizontal size={14} />
                          </button>
                          {moreId === r.id && canPlace && r.state !== "SEPARATED" && (
                            <div className="popover absolute right-0 z-20 mt-1 w-44">
                              <button type="button" className="menu-item w-full" onClick={() => { setMoreId(null); setTransferring(r); }}>
                                Transfer
                              </button>
                            </div>
                          )}
                        </div>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {filtered.length > 0 && (
          <div className="flex flex-col gap-3 border-t border-line px-5 py-3 text-xs text-fg-subtle sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2">
              <span>Rows per page</span>
              <select
                className="input h-8 w-[72px] text-xs"
                value={perPage}
                onChange={(e) => setPerPage(Number(e.target.value))}
                aria-label="Rows per page"
              >
                {[10, 25, 50].map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </div>
            <div className="flex items-center gap-3">
              <span className="tabular-nums">
                {(current - 1) * perPage + 1}–{Math.min(current * perPage, filtered.length)} of {filtered.length}
              </span>
              <div className="flex gap-1">
                <button className="btn-icon border border-line" onClick={() => setPage(current - 1)} disabled={current === 1} aria-label="Previous page">
                  <ChevronLeft size={15} />
                </button>
                <button className="btn-icon border border-line" onClick={() => setPage(current + 1)} disabled={current === totalPages} aria-label="Next page">
                  <ChevronRight size={15} />
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      <aside className="grid gap-4">
        <section className="card p-4">
          <p className="text-[13px] font-semibold text-fg">Employee summary</p>
          <div className="mt-3 flex items-center gap-4">
            <div
              className="h-20 w-20 shrink-0 rounded-full"
              style={{ background: `conic-gradient(${donut})` }}
              role="img"
              aria-label="Employees by status"
            />
            <ul className="space-y-1 text-[12px] text-fg-muted">
              {summary.map((p) => (
                <li key={p.label} className="flex items-center justify-between gap-3">
                  <span className="flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full" style={{ background: p.color }} />
                    {p.label}
                  </span>
                  <span className="tabular-nums font-medium text-fg">{p.n}</span>
                </li>
              ))}
            </ul>
          </div>
        </section>
        <section className="card p-4">
          <p className="text-[13px] font-semibold text-fg">Department-wise headcount</p>
          <ul className="mt-3 space-y-2">
            {headcount.length === 0 ? <li className="text-xs text-fg-subtle">No departments yet.</li> : headcount.slice(0, 6).map((d) => (
              <li key={d.name}>
                <div className="mb-0.5 flex justify-between text-[11px] text-fg-muted">
                  <span className="truncate">{d.name}</span>
                  <span className="tabular-nums">{d.n}</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                  <div className="h-full rounded-full bg-brand-500" style={{ width: `${(d.n / headMax) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
          <Link to="/reports" className="btn-ghost btn-sm mt-3 px-0">View full report</Link>
        </section>
        <section className="card p-4">
          <p className="text-[13px] font-semibold text-fg">Quick links</p>
          <div className="mt-2 flex flex-col items-start gap-1">
            {canPlace && <button type="button" className="btn-ghost btn-sm px-0" onClick={() => setAdding(true)}>Add an employee</button>}
            <button type="button" className="btn-ghost btn-sm px-0" onClick={() => toast.info("Bulk upload isn’t available", "Add employees one at a time.")}>Bulk upload</button>
            <button type="button" className="btn-ghost btn-sm px-0" onClick={() => toast.info("Open an employee", "Use More → Transfer on their row.")}>Employee transfer</button>
            <Link to="/reports" className="btn-ghost btn-sm px-0">Employee reports</Link>
          </div>
        </section>
      </aside>
      </div>

      <EmployeeSheet
        key={detail?.id ?? "none"}
        row={detail}
        canPlace={canPlace}
        canViewAccess={canViewAccess}
        canManageAccess={canManageAccess}
        canReadPayroll={canReadPayroll}
        canWritePayroll={canWritePayroll}
        onClose={() => setDetail(null)}
        onTransfer={() => { if (detail) { setTransferring(detail); setDetail(null); } }}
        onAction={(kind) => { if (detail) { setActing({ row: detail, kind }); setDetail(null); } }}
        onMoveCompany={() => { if (detail) { setMovingCompany(detail); setDetail(null); } }}
      />
      <AddEmployeeSheet open={adding} onClose={closeAdding} />
      <TransferSheet row={transferring} onClose={() => setTransferring(null)} />
      <MoveCompanySheet row={movingCompany} onClose={() => setMovingCompany(null)} />
      <PersonnelActionSheet subject={acting?.row ?? null} kind={acting?.kind ?? null} onClose={() => setActing(null)} />
      <SignInSlipsSheet employees={slipsFor} onClose={() => setSlipsFor(null)} />
    </>
  );
}

type EmployeeSheetTab = "overview" | "personal" | "lifecycle" | "salary" | "documents" | "attendance" | "kyc" | "access" | "workflow" | "payroll";

function EmployeeSheet({
  row,
  canPlace,
  canViewAccess,
  canManageAccess,
  canReadPayroll,
  canWritePayroll,
  onClose,
  onTransfer,
  onAction,
  onMoveCompany,
}: {
  row: Row | null;
  canPlace: boolean;
  canViewAccess: boolean;
  canManageAccess: boolean;
  canReadPayroll: boolean;
  canWritePayroll: boolean;
  onClose: () => void;
  onTransfer: () => void;
  onAction: (kind: ActionKind) => void;
  onMoveCompany: () => void;
}) {
  const { user } = useAuth();
  const [params] = useSearchParams();
  const canConfigureWorkflow = !!user?.permissions.some((p) => p === "*" || p === "approvals.manage");
  const canEditAttendance = !!user?.permissions.some((p) => p === "*" || p === "corrections.write");
  const [activeTab, setActiveTab] = useState<EmployeeSheetTab>(() => {
    const requested = params.get("tab") as EmployeeSheetTab | null;
    return requested && ["overview", "personal", "lifecycle", "salary", "documents", "attendance", "kyc", "access", "workflow", "payroll"].includes(requested)
      ? requested
      : "overview";
  });
  const [startPayrollEdit, setStartPayrollEdit] = useState(false);

  const compQuery = useQuery({
    queryKey: ["payroll", "compensation", row?.id],
    queryFn: () => payrollApi.compensation(row!.id),
    enabled: !!row && canReadPayroll,
  });
  const currentSalary = compQuery.data?.current ?? null;
  const kycQuery = useQuery({
    queryKey: ["kyc", row?.id],
    queryFn: () => kycApi.getEmployeeKyc(row!.id),
    enabled: !!row,
  });
  const pendingDocs = (kycQuery.data?.documents ?? []).filter((d) => d.status === "PENDING").length;

  const fields = row
    ? [
        { icon: Hash, label: "Employee ID", value: row.employeeNumber },
        { icon: Landmark, label: "Company", value: row.company },
        { icon: Building2, label: "Department", value: row.department },
        { icon: Users, label: "Team", value: row.team },
        { icon: Briefcase, label: "Designation", value: row.designation },
        ...(row.grade ? [{ icon: Layers, label: "Grade", value: row.grade }] : []),
        ...(row.positionTitle ? [{ icon: Armchair, label: "Position", value: row.positionTitle }] : []),
        ...(canReadPayroll
          ? [
              {
                icon: IndianRupee,
                label: "Annual CTC",
                value: currentSalary ? inr(currentSalary.annual_ctc) : "Not set",
              },
            ]
          : []),
        ...(row.role ? [{ icon: Shield, label: "Role", value: row.role }] : []),
        { icon: UserRound, label: "Reports to", value: row.manager },
        { icon: MapPin, label: "Location", value: row.location },
        { icon: CalendarDays, label: "Joined", value: `${format(new Date(row.hireDate), "d MMM yyyy")} · ${tenure(row.hireDate)}` },
        { icon: Cake, label: "Date of birth", value: row.dateOfBirth ? formatDateOnly(row.dateOfBirth) : "—" },
        ...(row.gender ? [{ icon: UserRound, label: "Gender", value: row.gender }] : []),
        // Only shown when known — the employee list doesn't carry login emails.
        ...(row.email ? [{ icon: Mail, label: "Email", value: row.email }] : []),
      ]
    : [];
  const isPlaced = !!row?.department;
  // HR can't run personnel actions on their own record (no self-promotion or self-confirmation).
  const isSelf = !!row && row.id === user?.employmentId;
  const available = row && canPlace && !isSelf ? actionsFor(row.state, isPlaced) : [];
  const { open: menuOpen, setOpen: setMenuOpen, ref: menuRef } = usePopover();

  return (
    <Sheet
      open={!!row}
      onClose={onClose}
      title="Employee profile"
      className="max-w-4xl"
      footer={row ? (
        <div className="flex items-center justify-between w-full">
          {activeTab !== "overview" ? (
            <button
              type="button"
              className="btn-secondary btn-sm"
              onClick={() => {
                setActiveTab("overview");
                setStartPayrollEdit(false);
              }}
            >
              Back to Overview
            </button>
          ) : <span />}
          <div className="flex items-center gap-2">
            {canWritePayroll && activeTab === "overview" && !isSelf && row.state !== "SEPARATED" && (
              <button
                type="button"
                className="btn-secondary btn-sm"
                onClick={() => {
                  setStartPayrollEdit(!currentSalary);
                  setActiveTab("payroll");
                }}
              >
                <IndianRupee size={14} /> {currentSalary ? "Revise payroll" : "Assign payroll"}
              </button>
            )}
            {canPlace && activeTab === "overview" && !isSelf && (
              <>
                {available.length > 0 && (
                  <div ref={menuRef} className="relative">
                    <button type="button" className="btn-secondary btn-sm" aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen((o) => !o)}>
                      Actions <ChevronDown size={14} />
                    </button>
                    {menuOpen && (
                      <div role="menu" className="popover absolute bottom-full right-0 mb-1 w-56">
                        {available.map((kind) => (
                          <button key={kind} type="button" role="menuitem"
                            className={`menu-item w-full ${kind === "SEPARATION" ? "hover:text-danger" : ""}`}
                            onClick={() => { setMenuOpen(false); onAction(kind); }}>
                            {ACTION_META[kind].menu}
                          </button>
                        ))}
                        {row.state !== "SEPARATED" && (user?.legalEntities.length ?? 0) > 1 && (
                          <button type="button" role="menuitem" className="menu-item w-full"
                            onClick={() => { setMenuOpen(false); onMoveCompany(); }}>
                            Move to another company
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )}
                {row.state !== "SEPARATED" && (
                  <button className="btn-primary btn-sm" onClick={onTransfer}>
                    <ArrowLeftRight size={14} /> {isPlaced ? "Transfer" : "Place in a department"}
                  </button>
                )}
              </>
            )}
            {canPlace && activeTab === "overview" && isSelf && (
              <span className="text-xs text-fg-subtle">Changes to your own employment are made by another HR user.</span>
            )}
          </div>
        </div>
      ) : undefined}
    >
      {row && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-center gap-4">
              <Avatar name={row.name} size="xl" employmentId={row.id} viewable />
              <div className="min-w-0">
                <p className="truncate text-lg font-semibold tracking-tight text-fg">{row.name}</p>
                <p className="truncate text-[13px] text-fg-muted">{[row.designation, row.department].filter(Boolean).join(" · ") || "—"}</p>
                <p className="mt-1 text-xs text-fg-subtle">
                  {row.employeeNumber} · {row.state.replaceAll("_", " ")} · Joined {format(new Date(row.hireDate), "d MMM yyyy")}
                </p>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn-secondary btn-sm" onClick={onClose}>← Employee list</button>
              {canPlace && !isSelf && row.state !== "SEPARATED" && (
                <button type="button" className="btn-secondary btn-sm" onClick={onTransfer}>Edit basic details</button>
              )}
              <button type="button" className="btn-primary btn-sm" onClick={() => setActiveTab("kyc")}>Edit full profile</button>
            </div>
          </div>
          {(canPlace || isSelf) && <ProfilePhotoControl employmentId={row.id} />}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <article className="rounded-xl border border-line px-3 py-2.5">
              <p className="text-[11px] uppercase tracking-wide text-fg-subtle">Current CTC</p>
              <p className="mt-1 text-sm font-semibold text-fg">{canReadPayroll ? (currentSalary ? inr(currentSalary.annual_ctc) : "Not set") : "—"}</p>
            </article>
            <article className="rounded-xl border border-line px-3 py-2.5">
              <p className="text-[11px] uppercase tracking-wide text-fg-subtle">Employment status</p>
              <p className="mt-1"><StatusBadge status={row.state} /></p>
            </article>
            <article className="rounded-xl border border-line px-3 py-2.5">
              <p className="text-[11px] uppercase tracking-wide text-fg-subtle">Probation</p>
              <p className="mt-1 text-sm font-semibold text-fg">{row.state === "PROBATION" ? "On probation" : "Not on probation"}</p>
            </article>
            <article className="rounded-xl border border-line px-3 py-2.5">
              <p className="text-[11px] uppercase tracking-wide text-fg-subtle">Documents awaiting approval</p>
              <p className="mt-1 text-sm font-semibold tabular-nums text-fg">{kycQuery.isPending ? "—" : pendingDocs}</p>
            </article>
          </div>

          <Tabs<EmployeeSheetTab>
            className="border-b border-line"
            value={activeTab}
            onChange={(t) => {
              setActiveTab(t);
              if (t !== "payroll") setStartPayrollEdit(false);
            }}
            items={[
              { value: "overview", label: "Employment overview" },
              { value: "personal", label: "Personal & contact" },
              { value: "lifecycle", label: "Employment lifecycle" },
              ...(canReadPayroll ? [{ value: "salary" as const, label: "Salary & increments" }] : []),
              { value: "documents", label: "Letters & documents" },
              { value: "attendance", label: "Attendance" },
              { value: "kyc", label: "KYC & Documents" },
              ...(canReadPayroll ? [{ value: "payroll" as const, label: "Payroll" }] : []),
              ...(canConfigureWorkflow ? [{ value: "workflow" as const, label: "Approval workflow" }] : []),
              ...(canViewAccess ? [{ value: "access" as const, label: "Access" }] : []),
            ]}
          />

          {activeTab === "overview" && (
            <>
              {!isPlaced && row.legalEntityId !== undefined && (
                <Notice title="Not yet placed in a department" tone="warning">
                  This employee was hired but hasn’t been assigned a department, job title or location yet.
                </Notice>
              )}
              <div>
                <p className="eyebrow mb-2">Employment</p>
                <dl className="divide-y divide-line rounded-xl border border-line">
                  {fields.map(({ icon: Icon, label, value }) => (
                    <div key={label} className="flex items-center gap-3 px-4 py-2.5 text-[13px]">
                      <Icon size={14} className="shrink-0 text-fg-subtle" />
                      <dt className="w-28 shrink-0 text-fg-subtle">{label}</dt>
                      <dd className="min-w-0 truncate font-medium text-fg">{value ?? "—"}</dd>
                    </div>
                  ))}
                </dl>
              </div>

              {canReadPayroll && (
                <div className="rounded-xl border border-line p-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <p className="eyebrow">Payroll & Compensation</p>
                      {currentSalary ? (
                        <>
                          <p className="mt-1 text-lg font-semibold tabular-nums text-fg">{inr(currentSalary.annual_ctc)}</p>
                          <p className="text-xs text-fg-subtle">
                            {currentSalary.structure_name} · from {format(new Date(`${currentSalary.effective_from}T00:00:00`), "d MMM yyyy")}
                          </p>
                        </>
                      ) : (
                        <p className="mt-1 text-sm text-fg-muted">No salary structure or CTC assigned yet.</p>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      {currentSalary && (
                        <button
                          type="button"
                          className="btn-secondary btn-sm"
                          onClick={() => {
                            setStartPayrollEdit(false);
                            setActiveTab("payroll");
                          }}
                        >
                          View breakup & history
                        </button>
                      )}
                      {canWritePayroll && !isSelf && row.state !== "SEPARATED" && (
                        <button
                          type="button"
                          className={currentSalary ? "btn-secondary btn-sm" : "btn-primary btn-sm"}
                          onClick={() => {
                            setStartPayrollEdit(true);
                            setActiveTab("payroll");
                          }}
                        >
                          <IndianRupee size={14} /> {currentSalary ? "Revise salary" : "Assign payroll"}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}

              <PersonnelHistory employmentId={row.id} canCancel={canPlace && !isSelf} />
              {canPlace && !isSelf && row.personId && <PriorServiceSection personId={row.personId} />}
            </>
          )}
          {activeTab === "personal" && (
            <PersonalContactSection
              employmentId={row.id}
              employeeNumber={row.employeeNumber}
              name={row.name}
              email={row.email}
              dateOfBirth={row.dateOfBirth}
              gender={row.gender}
            />
          )}
          {activeTab === "lifecycle" && (
            <LifecycleSection
              employmentId={row.id}
              company={row.company}
              department={row.department}
              designation={row.designation}
              manager={row.manager}
              location={row.location}
              stage={row.stage}
              hireDate={row.hireDate}
              state={row.state}
            />
          )}
          {activeTab === "salary" && canReadPayroll && <SalarySection employmentId={row.id} canRead={canReadPayroll} />}
          {activeTab === "documents" && <DocumentsSection employmentId={row.id} canVerify={canPlace} />}
          {activeTab === "attendance" && (
            <AttendanceRegister
              key={row.id}
              employmentId={row.id}
              canEdit={canEditAttendance && row.id !== user?.employmentId}
              showName={false}
            />
          )}
          {activeTab === "payroll" && canReadPayroll && (
            <EmployeeSalarySection
              key={`${row.id}-${startPayrollEdit}`}
              target={{
                employmentId: row.id,
                employeeName: row.name,
                employeeNumber: row.employeeNumber,
                designation: row.designation,
                department: row.department,
                company: row.company,
                legalEntityId: row.legalEntityId,
              }}
              canWrite={canWritePayroll && !isSelf}
              initialRevising={startPayrollEdit}
              onCloseForm={() => setStartPayrollEdit(false)}
            />
          )}
          {activeTab === "workflow" && canConfigureWorkflow && <EmployeeWorkflowSection key={row.id} employmentId={row.id} legalEntityId={row.legalEntityId} />}
          {activeTab === "kyc" && (
            <KycSection
              employmentId={row.id}
              employeeName={row.name}
              isHR={true}
            />
          )}
          {activeTab === "access" && canViewAccess && (
            <AccessSection
              employmentId={row.id}
              employeeName={row.name}
              canManage={canManageAccess}
            />
          )}
        </div>
      )}
    </Sheet>
  );
}

export type AddEmployeeInitial = Partial<{
  first: string; last: string; hireDate: string; entity: string;
  orgUnitId: string; jobId: string; locationId: string; managerEmploymentId: string;
}>;

/**
 * Hire someone. Also opened from Recruitment with the candidate's details filled in;
 * `onHired` then receives the new employment so the candidate can be linked to it.
 */
export function AddEmployeeSheet({ open, onClose, initial, onHired, title = "Add employee" }: {
  open: boolean;
  onClose: () => void;
  initial?: AddEmployeeInitial;
  onHired?: (employmentId: string) => Promise<unknown> | void;
  title?: string;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const empty = {
    first: "", last: "", number: "", hireDate: format(new Date(), "yyyy-MM-dd"),
    dob: "", gender: "", entity: "",
    orgUnitId: "", jobId: "", locationId: "", managerEmploymentId: "",
  };
  const [form, setForm] = useState(empty);
  const initialKey = open ? JSON.stringify(initial ?? {}) : "";
  const [lastInitialKey, setLastInitialKey] = useState("");
  if (initialKey !== lastInitialKey) {
    setLastInitialKey(initialKey);
    if (open && initial) {
      const clean = Object.fromEntries(Object.entries(initial).filter(([, v]) => v)) as AddEmployeeInitial;
      setForm({ ...empty, ...clean });
    }
  }
  const set = (k: "first" | "last" | "number" | "hireDate" | "dob" | "gender" | "entity") => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  const entities = useQuery({ queryKey: ["legal-entities"], queryFn: () => orgApi.listLegalEntities(), enabled: open });
  const entityId = form.entity || entities.data?.[0]?.id || "";
  const idSchemes = useQuery({ queryKey: ["employee-id-schemes"], queryFn: () => orgApi.listEmployeeIdSchemes(), enabled: open });
  const resolvedScheme = (idSchemes.data ?? []).find((s) => s.legal_entity_id === entityId)
    ?? (idSchemes.data ?? []).find((s) => !s.legal_entity_id);

  // Someone who already has a record is rejoined, not hired again: a second record splits
  // their history, leave and identity numbers in two.
  const everyone = useQuery({ queryKey: ["employees-picker"], queryFn: () => peopleApi.listAllEmployees(), enabled: open });
  const lookalikes = findPossibleDuplicates(everyone.data ?? [], { first: form.first, last: form.last, dob: form.dob });
  const [differentPerson, setDifferentPerson] = useState(false);
  const duplicateKey = lookalikes.map((p) => p.id).join(",");
  const [lastDuplicateKey, setLastDuplicateKey] = useState("");
  if (duplicateKey !== lastDuplicateKey) {
    setLastDuplicateKey(duplicateKey);
    setDifferentPerson(false);
  }

  const hire = useMutation({
    mutationFn: async () => {
      const person = await peopleApi.createPerson({
        legal_first_name: form.first.trim(),
        legal_last_name: form.last.trim(),
        date_of_birth: form.dob || null,
        gender: form.gender || null,
      });
      const employment = await peopleApi.createEmployment({
        person_id: person.id,
        legal_entity_id: entityId,
        employee_number: form.number.trim() || undefined,
        hire_date: form.hireDate,
      });
      if (form.orgUnitId && form.jobId && form.locationId) {
        await personnelActionsApi.create({
          employment_id: employment.id,
          type: "HIRE",
          effective_date: form.hireDate,
          changes: {
            org_unit_id: form.orgUnitId,
            job_id: form.jobId,
            location_id: form.locationId,
            manager_employment_id: form.managerEmploymentId || undefined,
          },
        });
        await onboardingApi.createCase(employment.id, form.hireDate).catch(() => {
          // Non-fatal — HR can start onboarding manually from the Onboarding page.
        });
      }
      return employment;
    },
    onSuccess: async (emp) => {
      if (onHired) {
        try {
          await onHired(emp.id);
        } catch (e) {
          toast.error("Employee added, but linking them back failed", errorMessage(e));
        }
      }
      qc.invalidateQueries({ queryKey: ["employees"] });
      qc.invalidateQueries({ queryKey: ["persons"] });
      qc.invalidateQueries({ queryKey: ["onboarding-cases-all"] });
      const placed = form.orgUnitId && form.jobId && form.locationId;
      toast.success(
        placed ? "Employee hired and placed" : "Employee added — not yet placed",
        placed ? `${form.first} ${form.last} · ${emp.employee_number}` : "Open their profile to assign a department",
      );
      setForm(empty);
      onClose();
    },
    onError: (e) => toast.error("Couldn’t add employee", errorMessage(e)),
  });

  const valid = form.first.trim() && form.last.trim() && (form.number.trim() || resolvedScheme) && form.hireDate && entityId
    && (lookalikes.length === 0 || differentPerson);
  const submit = (e: FormEvent) => { e.preventDefault(); if (valid) hire.mutate(); };

  return (
    <Sheet
      open={open}
      onClose={onClose}
      title={title}
      description="Creates their record and places them in a department."
      footer={
        <>
          <button className="btn-secondary" onClick={onClose}>Cancel</button>
          <button className="btn-primary" type="submit" form="add-employee" disabled={!valid || hire.isPending}>
            {hire.isPending ? "Adding…" : "Add employee"}
          </button>
        </>
      }
    >
      <form id="add-employee" onSubmit={submit} className="space-y-4">
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="ae-first">First name</label>
            <input id="ae-first" className="input" value={form.first} onChange={set("first")} autoComplete="off" />
          </div>
          <div>
            <label className="label" htmlFor="ae-last">Last name</label>
            <input id="ae-last" className="input" value={form.last} onChange={set("last")} autoComplete="off" />
          </div>
        </div>
        {lookalikes.length > 0 && (
          <Notice tone="warning" title="This person may already be in the system">
            <ul className="mt-1 space-y-0.5" data-testid="hire-lookalikes">
              {lookalikes.slice(0, 5).map((p) => (
                <li key={p.id}>{p.full_name ?? `${p.first_name} ${p.last_name}`} · {p.employee_number} · {p.employment_state.toLowerCase()}</li>
              ))}
            </ul>
            <p className="mt-2">
              If this is the same person coming back, close this and open their profile, then choose <strong>Rehire</strong>:
              their history and leave stay together and one UAN follows them for life.
            </p>
            <label className="mt-2 flex items-center gap-2">
              <input type="checkbox" checked={differentPerson} onChange={(e) => setDifferentPerson(e.target.checked)} />
              <span>This is a different person</span>
            </label>
          </Notice>
        )}
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="ae-dob">Date of birth <span className="font-normal text-fg-subtle">(optional)</span></label>
            <input id="ae-dob" type="date" className="input" value={form.dob} onChange={set("dob")} />
          </div>
          <div>
            <label className="label" htmlFor="ae-gender">Gender <span className="font-normal text-fg-subtle">(optional)</span></label>
            <select id="ae-gender" className="input" value={form.gender} onChange={set("gender")}>
              <option value="">Choose…</option>
              <option value="MALE">Male</option>
              <option value="FEMALE">Female</option>
              <option value="OTHER">Other</option>
            </select>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="ae-num">
              Employee ID {resolvedScheme && <span className="font-normal text-fg-subtle">(optional — auto-generated)</span>}
            </label>
            <input
              id="ae-num" className="input font-mono"
              placeholder={resolvedScheme ? `Auto: ${resolvedScheme.preview}` : "Enter employee ID"}
              value={form.number} onChange={set("number")}
            />
          </div>
          <div>
            <label className="label" htmlFor="ae-date">Date of joining</label>
            <input id="ae-date" type="date" className="input" value={form.hireDate} onChange={set("hireDate")} />
          </div>
        </div>
        <div>
          <label className="label" htmlFor="ae-entity">Company</label>
          <select
            id="ae-entity" className="input" value={entityId} disabled={!entities.data?.length}
            onChange={(e) => setForm((f) => ({ ...f, entity: e.target.value, orgUnitId: "", jobId: "", locationId: "", managerEmploymentId: "" }))}
          >
            {!entities.data?.length && <option value="">{entities.isLoading ? "Loading…" : "No companies found"}</option>}
            {entities.data?.map((le) => <option key={le.id} value={le.id}>{le.name}</option>)}
          </select>
          {entities.isError && <p className="hint text-danger">Couldn’t load companies — is the API running?</p>}
          {entities.data && !entities.data.length && <p className="hint">No companies yet — add one from Organization first.</p>}
        </div>

        {entityId && (
          <PlacementFields
            legalEntityId={entityId}
            values={{ orgUnitId: form.orgUnitId, jobId: form.jobId, locationId: form.locationId, managerEmploymentId: form.managerEmploymentId }}
            onChange={(v) => setForm((f) => ({ ...f, ...v }))}
          />
        )}
        <p className="hint">
          Leaving department, designation or location blank adds the employee without placing them — you can place them later from their profile.
        </p>
      </form>
    </Sheet>
  );
}

function TransferSheet({ row, onClose }: { row: Row | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({ orgUnitId: "", jobId: "", locationId: "", managerEmploymentId: "", effectiveDate: format(new Date(), "yyyy-MM-dd") });
  const [overrideReason, setOverrideReason] = useState("");
  // Placement fields a connected app (e.g. the ERP) owns for this employee.
  const control = useQuery({
    queryKey: ["field-control", row?.id],
    queryFn: () => integrationsApi.fieldControl(row!.id),
    enabled: !!row,
  });
  const placementLocks = (control.data ?? []).filter(
    (f) => f.locked && ["department", "location", "designation", "manager"].includes(f.field),
  );
  const managedBy = placementLocks[0]?.owner_name ?? null;
  const changesLocked = !!row && placementLocks.some((f) =>
    (f.field === "department" && form.orgUnitId !== (row.orgUnitId ?? ""))
    || (f.field === "location" && form.locationId !== (row.locationId ?? ""))
    || (f.field === "designation" && form.jobId !== (row.jobId ?? ""))
    || (f.field === "manager" && form.managerEmploymentId !== (row.managerEmploymentId ?? "")));
  const overrideAllowed = placementLocks.every((f) => f.override === "WITH_REASON" || f.override === "WITH_APPROVAL");
  const overrideNeedsApproval = placementLocks.some((f) => f.override === "WITH_APPROVAL");

  // Reset/prefill whenever a different employee is opened.
  const key = row?.id ?? "";
  const [lastKey, setLastKey] = useState(key);
  if (key !== lastKey) {
    setLastKey(key);
    setForm({
      orgUnitId: row?.orgUnitId ?? "", jobId: row?.jobId ?? "", locationId: row?.locationId ?? "",
      managerEmploymentId: row?.managerEmploymentId ?? "", effectiveDate: format(new Date(), "yyyy-MM-dd"),
    });
  }

  const transfer = useMutation({
    mutationFn: async () => {
      if (!row) return;
      return personnelActionsApi.create({
        employment_id: row.id,
        type: "TRANSFER",
        effective_date: form.effectiveDate,
        changes: {
          org_unit_id: form.orgUnitId || undefined,
          job_id: form.jobId || undefined,
          location_id: form.locationId || undefined,
          manager_employment_id: form.managerEmploymentId || undefined,
        },
        override_reason: changesLocked ? overrideReason.trim() : undefined,
      });
    },
    onSuccess: (action) => {
      qc.invalidateQueries({ queryKey: ["employees"] });
      if (action?.status === "PENDING_APPROVAL") toast.success("Sent for approval", `${row?.name}: the move applies once it is approved.`);
      else toast.success("Employee moved", row?.name);
      setOverrideReason("");
      onClose();
    },
    onError: (e) => toast.error("Couldn’t move employee", errorMessage(e)),
  });

  const valid = !!(row && form.orgUnitId && form.jobId && form.locationId && form.effectiveDate)
    && (!changesLocked || (overrideAllowed && overrideReason.trim().length >= 3));
  const submit = (e: FormEvent) => { e.preventDefault(); if (valid) transfer.mutate(); };

  return (
    <Sheet
      open={!!row}
      onClose={onClose}
      title={row ? `Move ${row.name}` : "Move employee"}
      description="Creates a new effective-dated assignment — full history is kept."
      footer={
        <>
          <button className="btn-secondary" onClick={onClose}>Cancel</button>
          <button className="btn-primary" type="submit" form="transfer-employee" disabled={!valid || transfer.isPending}>
            {transfer.isPending ? "Moving…" : "Move employee"}
          </button>
        </>
      }
    >
      {row && (
        <form id="transfer-employee" onSubmit={submit} className="space-y-4">
          <div>
            <label className="label" htmlFor="tr-date">Effective from</label>
            <input
              id="tr-date" type="date" className="input" value={form.effectiveDate}
              onChange={(e) => setForm((f) => ({ ...f, effectiveDate: e.target.value }))}
            />
          </div>
          {managedBy && (
            <Notice tone="info" title={`Managed in ${managedBy}`}>
              {placementLocks.map((f) => f.label.toLowerCase()).join(", ")} for this employee {placementLocks.length === 1 ? "comes" : "come"} from {managedBy}.
              {!overrideAllowed
                ? " Change it there."
                : overrideNeedsApproval
                  ? " You can request a change here with a reason; it applies once approved, and the next update from the app replaces it."
                  : " You can change it here with a reason; the next update from the app replaces it."}
            </Notice>
          )}
          <PlacementFields
            legalEntityId={row.legalEntityId ?? ""}
            values={form}
            onChange={(v) => setForm((f) => ({ ...f, ...v }))}
            excludeEmploymentId={row.id}
          />
          {changesLocked && overrideAllowed && (
            <div>
              <label className="label" htmlFor="tr-override">Reason for changing it here</label>
              <input id="tr-override" className="input" value={overrideReason} placeholder="e.g. ERP is down; urgent move"
                onChange={(e) => setOverrideReason(e.target.value)} />
              <p className="mt-1 text-xs text-fg-subtle">Recorded in the employee's change history.</p>
            </div>
          )}
        </form>
      )}
    </Sheet>
  );
}
