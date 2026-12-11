import { useMemo, useState, type CSSProperties, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, ExternalLink, Plus, Search, ShieldCheck, Users } from "lucide-react";
import { kycApi, type KycStatus, type StatutoryRecordItem } from "../api/kyc";
import { Sheet } from "../components/ui/Overlay";
import { Skeleton } from "../components/ui/Feedback";
import { errorMessage, useToast } from "../components/ui/Toast";
import { useAuth } from "../context/AuthContext";
import { GOVERNMENT_PORTALS, linkHost } from "../lib/statutoryLinks";

/** HR and Accounts (dashboard.hr) manage all-employee PF/ESIC records and employer portals. */
const EMPLOYER_PERMISSIONS = ["*", "dashboard.hr", "kyc.read"];
const WRITE_PERMISSIONS = ["*", "kyc.write", "people.write"];

const PORTAL_COLORS: [string, string, string][] = [
  ["#2563eb", "#60a5fa", "rgba(37, 99, 235, 0.14)"],
  ["#0284c7", "#38bdf8", "rgba(14, 165, 233, 0.14)"],
  ["#3b82f6", "#93c5fd", "rgba(59, 130, 246, 0.14)"],
  ["#1d4ed8", "#60a5fa", "rgba(29, 78, 216, 0.14)"],
  ["#0ea5e9", "#7dd3fc", "rgba(14, 165, 233, 0.14)"],
];

const KYC_PILL: Record<KycStatus, { label: string; bg: string; fg: string }> = {
  VERIFIED: { label: "Verified", bg: "rgba(22, 163, 74, 0.15)", fg: "#22c55e" },
  SUBMITTED: { label: "Submitted", bg: "rgba(37, 99, 235, 0.15)", fg: "#60a5fa" },
  ACTION_REQUIRED: { label: "Action Required", bg: "rgba(245, 158, 11, 0.15)", fg: "#fbbf24" },
  REJECTED: { label: "Rejected", bg: "rgba(220, 38, 38, 0.15)", fg: "#f87171" },
  DRAFT: { label: "Pending", bg: "rgba(245, 158, 11, 0.15)", fg: "#fbbf24" },
  NOT_SUBMITTED: { label: "Not on file", bg: "rgba(148, 163, 184, 0.15)", fg: "#94a3b8" },
};

function downloadCsv(filename: string, rows: (string | number | null | undefined)[][]) {
  const csv = rows
    .map((r) => r.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(","))
    .join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function StatutoryPage() {
  const { user } = useAuth();
  const showEmployer = !!user?.permissions.some((p) => EMPLOYER_PERMISSIONS.includes(p));
  const canEdit = !!user?.permissions.some((p) => WRITE_PERMISSIONS.includes(p));
  const hasEmployment = !!user?.employmentId;

  const [empSearch, setEmpSearch] = useState("");
  const [editing, setEditing] = useState<StatutoryRecordItem | null>(null);
  const [adding, setAdding] = useState(false);

  const [portalCategory, setPortalCategory] = useState("All portals");
  const [portalQuery, setPortalQuery] = useState("");

  const statutory = useQuery({
    queryKey: ["kyc", "statutory"],
    queryFn: () => kycApi.listStatutory(),
    enabled: showEmployer,
  });

  const records = statutory.data ?? [];
  const populatedRecords = useMemo(
    () => records.filter((r) => !!(r.uan_number || r.pf_number || r.esi_number)),
    [records],
  );
  const filteredRecords = useMemo(() => {
    const q = empSearch.trim().toLowerCase();
    if (!q) return populatedRecords;
    return populatedRecords.filter((r) =>
      `${r.employee_number} ${r.employee_name} ${r.department ?? ""} ${r.uan_number ?? ""} ${r.pf_number ?? ""} ${r.esi_number ?? ""}`
        .toLowerCase()
        .includes(q),
    );
  }, [populatedRecords, empSearch]);

  const visiblePortals = useMemo(
    () => (showEmployer ? GOVERNMENT_PORTALS : GOVERNMENT_PORTALS.filter((p) => p.employee)),
    [showEmployer],
  );
  const portalCategories = useMemo(
    () => ["All portals", ...Array.from(new Set(visiblePortals.map((p) => p.cat)))],
    [visiblePortals],
  );

  const filteredPortals = useMemo(() => {
    const q = portalQuery.trim().toLowerCase();
    return visiblePortals.filter(
      (p) =>
        (portalCategory === "All portals" || p.cat === portalCategory) &&
        (!q || `${p.name} ${p.tag} ${p.desc} ${p.cat}`.toLowerCase().includes(q)),
    );
  }, [visiblePortals, portalCategory, portalQuery]);

  const handleExportRecords = () => {
    downloadCsv(`pf_esic_${new Date().toISOString().slice(0, 10)}.csv`, [
      ["Employee ID", "Employee Name", "Department", "UAN", "PF Number", "ESIC IP Number", "KYC Status"],
      ...filteredRecords.map((r) => [
        r.employee_number,
        r.employee_name,
        r.department ?? "",
        r.uan_number ?? "",
        r.pf_number ?? "",
        r.esi_number ?? "",
        KYC_PILL[r.kyc_status]?.label ?? r.kyc_status,
      ]),
    ]);
  };

  const handleExportDirectory = () => {
    downloadCsv("Suraj_HR_Government_Portal_Directory.csv", [
      ["Category", "Portal", "Purpose", "Official URL", "HR benefit", "Important note"],
      ...visiblePortals.map((p) => [p.cat, p.name, p.desc, p.url, p.benefit, p.note]),
    ]);
  };

  return (
    <div className="st-page">
      <style>{CSS}</style>

      <nav className="st-crumb" aria-label="Breadcrumb">
        <Link to="/dashboard">Home</Link>
        <span>/</span>
        <span>PF &amp; ESIC</span>
      </nav>

      <header className="st-head">
        <div>
          <h1>PF &amp; ESIC</h1>
          <p>
            {showEmployer
              ? "Maintain employee UAN, PF account, ESIC IP and KYC details, and access official portals."
              : "View your PF, UAN, and ESIC numbers and open official employee portals."}
          </p>
        </div>
        {showEmployer && (
          <div className="st-actions">
            <button type="button" className="st-btn" onClick={handleExportRecords}>
              <Download size={15} /> Export CSV
            </button>
            {canEdit && (
              <button type="button" className="st-btn primary" onClick={() => setAdding(true)}>
                <Plus size={15} /> Add details
              </button>
            )}
          </div>
        )}
      </header>

      {hasEmployment && <MyNumbers />}

      {showEmployer && (
        <section className="st-section" aria-label="Employee PF and ESIC register">
          <div className="st-cards">
            <div className="st-metric" style={{ "--st-accent": "#3b82f6", "--st-tint": "rgba(59, 130, 246, 0.18)" } as CSSProperties}>
              <span className="st-metric-label">Records</span>
              <strong>{populatedRecords.length}</strong>
              <small>PF / ESIC</small>
            </div>
            <div className="st-metric" style={{ "--st-accent": "#38bdf8", "--st-tint": "rgba(56, 189, 248, 0.16)" } as CSSProperties}>
              <span className="st-metric-label">UAN recorded</span>
              <strong>{populatedRecords.filter((r) => !!r.uan_number).length}</strong>
              <small>Employees</small>
            </div>
            <div className="st-metric" style={{ "--st-accent": "#60a5fa", "--st-tint": "rgba(96, 165, 250, 0.16)" } as CSSProperties}>
              <span className="st-metric-label">PF numbers</span>
              <strong>{populatedRecords.filter((r) => !!r.pf_number).length}</strong>
              <small>Employees</small>
            </div>
            <div className="st-metric" style={{ "--st-accent": "#818cf8", "--st-tint": "rgba(129, 140, 248, 0.16)" } as CSSProperties}>
              <span className="st-metric-label">ESIC IP numbers</span>
              <strong>{populatedRecords.filter((r) => !!r.esi_number).length}</strong>
              <small>Employees</small>
            </div>
          </div>

          <div className="st-panel">
            <div className="st-panel-head">
              <div className="st-panel-title">
                <Users size={16} />
                <h2>Employee PF &amp; ESIC Register</h2>
              </div>
              <label className="st-search">
                <Search size={14} />
                <input
                  value={empSearch}
                  onChange={(e) => setEmpSearch(e.target.value)}
                  placeholder="Search name, ID, UAN, PF, ESIC..."
                  aria-label="Search employee statutory records"
                />
              </label>
            </div>

            {statutory.isPending ? (
              <div className="p-4">
                <Skeleton className="h-36 rounded-xl" />
              </div>
            ) : (
              <div className="st-table-wrap">
                <table className="st-table">
                  <thead>
                    <tr>
                      <th>Employee ID</th>
                      <th>Name</th>
                      <th>UAN</th>
                      <th>PF number</th>
                      <th>ESIC IP</th>
                      <th>KYC</th>
                      {canEdit && <th>Action</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRecords.length === 0 ? (
                      <tr>
                        <td colSpan={canEdit ? 7 : 6} className="st-empty">
                          No employee records found.
                        </td>
                      </tr>
                    ) : (
                      filteredRecords.map((r) => {
                        const pill = KYC_PILL[r.kyc_status] ?? KYC_PILL.NOT_SUBMITTED;
                        return (
                          <tr key={r.employment_id}>
                            <td className="font-mono">{r.employee_number}</td>
                            <td>
                              <strong>{r.employee_name}</strong>
                              {r.department && <div className="st-sub">{r.department}</div>}
                            </td>
                            <td className="font-mono">{r.uan_number || "—"}</td>
                            <td className="font-mono">{r.pf_number || "—"}</td>
                            <td className="font-mono">{r.esi_number || "—"}</td>
                            <td>
                              <span className="st-pill" style={{ background: pill.bg, color: pill.fg }}>
                                {pill.label}
                              </span>
                            </td>
                            {canEdit && (
                              <td>
                                <button type="button" className="st-btn sm" onClick={() => setEditing(r)}>
                                  Edit
                                </button>
                              </td>
                            )}
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}

      <section className="srgov-wrap" aria-label="Government HR and Organisation Portal Directory">
        {showEmployer ? (
          <>
            <div className="st-panel-head" style={{ padding: "4px 0 0", borderBottom: 0 }}>
              <div className="st-panel-title">
                <h2>Government HR &amp; Organisation Portal Directory</h2>
              </div>
              <span className="st-sub">{visiblePortals.length} portals</span>
            </div>

            <div className="st-cards">
              <div className="st-metric" style={{ "--st-accent": "#3b82f6", "--st-tint": "rgba(59, 130, 246, 0.10)" } as CSSProperties}>
                <span className="st-metric-label">All portals</span>
                <strong>{visiblePortals.length}</strong>
              </div>
              <div className="st-metric" style={{ "--st-accent": "#38bdf8", "--st-tint": "rgba(56, 189, 248, 0.10)" } as CSSProperties}>
                <span className="st-metric-label">PF &amp; social security</span>
                <strong>{visiblePortals.filter((p) => p.cat === "PF & Social Security").length}</strong>
              </div>
              <div className="st-metric" style={{ "--st-accent": "#60a5fa", "--st-tint": "rgba(96, 165, 250, 0.10)" } as CSSProperties}>
                <span className="st-metric-label">Labour &amp; workplace</span>
                <strong>{visiblePortals.filter((p) => ["Labour Compliance", "Workplace & Grievance"].includes(p.cat)).length}</strong>
              </div>
              <div className="st-metric" style={{ "--st-accent": "#818cf8", "--st-tint": "rgba(129, 140, 248, 0.10)" } as CSSProperties}>
                <span className="st-metric-label">Recruitment &amp; identity</span>
                <strong>{visiblePortals.filter((p) => ["Recruitment & Skills", "Identity & Documents"].includes(p.cat)).length}</strong>
              </div>
            </div>

            <div className="srgov-toolbar">
              <label className="st-search flex-1">
                <Search size={14} />
                <input
                  type="search"
                  placeholder="Search portal, PF, ESIC, Aadhaar, PAN, labour, recruitment..."
                  value={portalQuery}
                  onChange={(e) => setPortalQuery(e.target.value)}
                />
              </label>
              <button type="button" className="st-btn" onClick={handleExportDirectory}>
                <Download size={14} /> Export directory
              </button>
            </div>

            <div className="srgov-cats">
              {portalCategories.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  className={`srgov-filter ${portalCategory === cat ? "active" : ""}`}
                  onClick={() => setPortalCategory(cat)}
                >
                  {cat}
                </button>
              ))}
            </div>
          </>
        ) : (
          <div className="st-panel-head" style={{ padding: "4px 0 0", borderBottom: 0 }}>
            <div className="st-panel-title">
              <h2>Employee Self-Service Portals</h2>
            </div>
          </div>
        )}

        <div className="srgov-grid">
          {filteredPortals.length === 0 ? (
            <div className="srgov-empty">No government portals match your search.</div>
          ) : (
            filteredPortals.map((p, i) => {
              const [accent, accent2, soft] = PORTAL_COLORS[i % PORTAL_COLORS.length];
              return (
                <article
                  key={p.name}
                  className="srgov-card"
                  style={{ "--srgov-accent": accent, "--srgov-accent2": accent2, "--srgov-soft": soft } as CSSProperties}
                >
                  <div className="srgov-card-top">
                    <span className="srgov-icon">{p.icon}</span>
                    <div className="min-w-0 flex-1">
                      <h3>{p.name}</h3>
                      <span className="srgov-tag">{p.tag}</span>
                    </div>
                  </div>
                  <p className="srgov-desc">{p.desc}</p>
                  {showEmployer && (
                    <div className="srgov-note">
                      <b>HR use:</b> {p.benefit.replace(/^HR use:\s*/i, "")}
                    </div>
                  )}
                  <div className="srgov-card-actions">
                    <span className="srgov-domain">{linkHost(p.url)}</span>
                    <a className="srgov-open" href={p.url} target="_blank" rel="noopener noreferrer">
                      Open official site <ExternalLink size={12} />
                    </a>
                  </div>
                </article>
              );
            })
          )}
        </div>

        <div className="srgov-disclaimer">
          <b>Use and compliance note:</b> This is a shortcut directory, not a government service or legal-compliance checker. Portal features, eligibility, filing dates and rules can change. Verify the current instructions on the linked official website before filing or making employment decisions. Never save employee Aadhaar/PAN/EPFO passwords, OTPs or sensitive credentials in this HRMS directory.
        </div>
      </section>

      {(adding || editing) && (
        <EditStatutorySheet
          records={records}
          initial={editing}
          onClose={() => {
            setAdding(false);
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}

function MyNumbers() {
  const kyc = useQuery({ queryKey: ["kyc", "me"], queryFn: () => kycApi.getMyKyc(), retry: false });
  if (kyc.isPending) return <Skeleton className="h-24 rounded-xl" />;
  if (kyc.isError) return null;
  const rows: [string, string | null][] = [
    ["UAN", kyc.data.uan_number],
    ["PF number", kyc.data.pf_number],
    ["ESI (IP) number", kyc.data.esi_number],
  ];
  const missing = rows.filter(([, v]) => !v).length;

  return (
    <section className="st-section">
      <div className="st-panel p-4">
        <div className="flex items-center gap-2 mb-3">
          <ShieldCheck size={16} className="text-accent" />
          <p className="eyebrow m-0">Your numbers</p>
        </div>
        <dl className="grid gap-3 sm:grid-cols-3">
          {rows.map(([label, value]) => (
            <div key={label} className="st-my-tile">
              <dt className="text-xs text-fg-subtle">{label}</dt>
              <dd className={`mt-0.5 font-mono text-sm ${value ? "font-medium text-fg" : "text-fg-subtle"}`}>
                {value ?? "Not on file"}
              </dd>
            </div>
          ))}
        </dl>
        {missing > 0 && (
          <p className="mt-3 text-xs text-fg-muted">
            Missing numbers can be added in{" "}
            <Link to="/profile?tab=kyc" className="font-medium text-accent hover:underline">
              Profile → KYC
            </Link>
            .
          </p>
        )}
      </div>
    </section>
  );
}

function EditStatutorySheet({
  records,
  initial,
  onClose,
}: {
  records: StatutoryRecordItem[];
  initial: StatutoryRecordItem | null;
  onClose: () => void;
}) {
  const toast = useToast();
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState(initial?.employment_id ?? records[0]?.employment_id ?? "");
  const currentRecord = useMemo(
    () => records.find((r) => r.employment_id === selectedId) ?? initial,
    [records, selectedId, initial],
  );

  const [uan, setUan] = useState(currentRecord?.uan_number ?? "");
  const [pf, setPf] = useState(currentRecord?.pf_number ?? "");
  const [esi, setEsi] = useState(currentRecord?.esi_number ?? "");

  const handleEmployeeChange = (id: string) => {
    setSelectedId(id);
    const match = records.find((r) => r.employment_id === id);
    setUan(match?.uan_number ?? "");
    setPf(match?.pf_number ?? "");
    setEsi(match?.esi_number ?? "");
  };

  const save = useMutation({
    mutationFn: async () => {
      if (!currentRecord) throw new Error("Please select an employee.");
      return kycApi.updateEmployeeKyc(currentRecord.employment_id, {
        version: currentRecord.version,
        uan_number: uan.trim() || null,
        pf_number: pf.trim() || null,
        esi_number: esi.trim() || null,
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["kyc"] });
      toast.success("PF & ESIC details saved.");
      onClose();
    },
    onError: (err) => toast.error("Could not save details", errorMessage(err)),
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };

  return (
    <Sheet
      open
      onClose={onClose}
      title={initial ? `Edit PF & ESIC · ${initial.employee_name}` : "Add PF & ESIC details"}
      description="Updates the employee's KYC statutory numbers directly."
      footer={
        <>
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" form="st-form" className="btn-primary" disabled={!selectedId || save.isPending}>
            {save.isPending ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      <form id="st-form" className="space-y-4" onSubmit={handleSubmit}>
        <div>
          <label className="label" htmlFor="st-emp">
            Employee
          </label>
          <select
            id="st-emp"
            className="input"
            value={selectedId}
            disabled={!!initial}
            onChange={(e) => handleEmployeeChange(e.target.value)}
          >
            {records.map((r) => (
              <option key={r.employment_id} value={r.employment_id}>
                {r.employee_name} · {r.employee_number}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="st-uan">
            UAN (12 digits)
          </label>
          <input
            id="st-uan"
            className="input font-mono"
            value={uan}
            onChange={(e) => setUan(e.target.value)}
            placeholder="e.g. 101234567890"
            maxLength={20}
          />
        </div>
        <div>
          <label className="label" htmlFor="st-pf">
            PF number
          </label>
          <input
            id="st-pf"
            className="input font-mono"
            value={pf}
            onChange={(e) => setPf(e.target.value)}
            placeholder="e.g. MH/BAN/0012345/000/0000123"
            maxLength={40}
          />
        </div>
        <div>
          <label className="label" htmlFor="st-esi">
            ESIC IP number
          </label>
          <input
            id="st-esi"
            className="input font-mono"
            value={esi}
            onChange={(e) => setEsi(e.target.value)}
            placeholder="e.g. 3112345678"
            maxLength={40}
          />
        </div>
      </form>
    </Sheet>
  );
}

const CSS = `
.st-page { color: rgb(var(--fg)); display: grid; gap: 18px; padding-bottom: 24px; }
.st-crumb { display: flex; align-items: center; gap: 6px; font-size: 13px; color: rgb(var(--fg-subtle)); }
.st-crumb a { color: rgb(var(--fg-subtle)); }
.st-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 12px; }
.st-head h1 { margin: 0; font-size: 24px; font-weight: 700; letter-spacing: -0.02em; }
.st-head p { margin: 4px 0 0; color: rgb(var(--fg-muted)); font-size: 13px; }
.st-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.st-btn {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid rgb(var(--line)); background: rgb(var(--surface)); color: rgb(var(--fg));
  border-radius: 9px; padding: 8px 13px; font-size: 12px; font-weight: 600; cursor: pointer;
  transition: transform .2s ease, box-shadow .2s ease, border-color .2s ease;
}
.st-btn:hover { transform: translateY(-2px); box-shadow: 0 8px 18px rgba(15, 23, 42, 0.16); border-color: #60a5fa; }
.st-btn.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.st-btn.sm { padding: 5px 10px; font-size: 11px; }

.st-section { display: grid; gap: 14px; }
.st-cards { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.st-metric {
  border: 1px solid rgb(var(--line)); border-top: 3px solid var(--st-accent, #2563eb);
  border-radius: 13px; padding: 14px 16px;
  background: linear-gradient(180deg, var(--st-tint) 0%, rgb(var(--surface)) 82%);
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.06);
  transition: transform .22s ease, box-shadow .22s ease, border-color .22s ease;
}
.st-metric:hover { transform: translateY(-4px) scale(1.01); box-shadow: 0 12px 24px rgba(37, 99, 235, 0.16); border-color: var(--st-accent); }
.st-metric-label { display: block; font-size: 11px; color: rgb(var(--fg-muted)); font-weight: 600; }
.st-metric strong { display: block; font-size: 26px; font-weight: 700; margin-top: 4px; color: rgb(var(--fg)); font-variant-numeric: tabular-nums; }
.st-metric small { display: block; font-size: 11px; color: rgb(var(--fg-subtle)); margin-top: 2px; }

.st-panel { background: rgb(var(--surface)); border: 1px solid rgb(var(--line)); border-radius: 13px; overflow: hidden; }
.st-panel-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid rgb(var(--line)); }
.st-panel-title { display: flex; align-items: center; gap: 8px; }
.st-panel-title h2 { margin: 0; font-size: 15px; font-weight: 600; }
.st-search { display: flex; align-items: center; gap: 8px; background: rgb(var(--muted)); border: 1px solid rgb(var(--line)); border-radius: 9px; padding: 0 11px; color: rgb(var(--fg-subtle)); min-width: 240px; }
.st-search input { border: 0; background: transparent; color: rgb(var(--fg)); font-size: 12px; padding: 8px 0; outline: none; width: 100%; }

.st-table-wrap { overflow-x: auto; }
.st-table { width: 100%; border-collapse: collapse; font-size: 12px; white-space: nowrap; }
.st-table th { text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: rgb(var(--fg-subtle)); font-weight: 600; padding: 10px 14px; border-bottom: 1px solid rgb(var(--line)); }
.st-table td { padding: 11px 14px; border-bottom: 1px solid rgb(var(--line)); color: rgb(var(--fg)); vertical-align: middle; }
.st-table tbody tr:hover td { background: rgba(59, 130, 246, 0.06); }
.st-sub { font-size: 11px; color: rgb(var(--fg-subtle)); margin-top: 1px; }
.st-pill { display: inline-block; border-radius: 999px; padding: 3px 9px; font-size: 11px; font-weight: 700; }
.st-empty { padding: 28px; text-align: center; color: rgb(var(--fg-subtle)); }
.st-my-tile { padding: 10px 12px; border-radius: 10px; background: rgb(var(--muted)); border: 1px solid rgb(var(--line)); }

.srgov-wrap { display: grid; gap: 14px; margin-top: 4px; }
.srgov-head {
  padding: 18px 20px; border-radius: 15px;
  background: linear-gradient(115deg, #102b4c, #243d78 68%, #433b86);
  color: #fff; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.25);
  transition: transform .25s ease, box-shadow .25s ease;
}
.srgov-head:hover { transform: translateY(-3px); box-shadow: 0 16px 32px rgba(15, 23, 42, 0.35); }
.srgov-head h2 { font-size: 18px; margin: 0 0 4px; font-weight: 700; }
.srgov-head p { font-size: 12px; color: #dbe8ff; margin: 0; }
.srgov-head-badge { font-size: 11px; font-weight: 600; background: rgba(255,255,255,0.16); color: #fff; border-radius: 999px; padding: 5px 11px; white-space: nowrap; }

.srgov-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.srgov-cats { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.srgov-filter {
  border: 1px solid rgb(var(--line)); background: rgb(var(--surface)); color: rgb(var(--fg-muted));
  padding: 7px 12px; border-radius: 9px; font-size: 11px; font-weight: 600; cursor: pointer;
  transition: transform .2s ease, background .2s ease, border-color .2s ease, color .2s ease;
}
.srgov-filter:hover, .srgov-filter.active {
  background: rgba(37, 99, 235, 0.16); color: #60a5fa; border-color: rgba(96, 165, 250, 0.5); transform: translateY(-1px);
}

.srgov-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.srgov-card {
  position: relative; overflow: hidden; display: flex; flex-direction: column; min-height: 175px;
  padding: 15px 15px 14px 18px; border: 1px solid rgb(var(--line)); border-radius: 13px;
  background: rgb(var(--surface));
  transition: transform .22s ease, box-shadow .22s ease, border-color .22s ease;
}
.srgov-card::before { content: ""; position: absolute; inset: 0 auto 0 0; width: 3px; background: var(--srgov-accent); }
.srgov-card:hover { transform: translateY(-4px); box-shadow: 0 12px 24px rgba(15, 23, 42, 0.16); border-color: var(--srgov-accent); }

.srgov-card-top { display: flex; align-items: center; gap: 10px; }
.srgov-icon {
  width: 34px; height: 34px; flex: none; border-radius: 9px; display: grid; place-items: center;
  background: var(--srgov-soft); color: var(--srgov-accent); font-size: 16px; font-weight: 700;
}
.srgov-card h3 { font-size: 13px; font-weight: 600; margin: 0 0 3px; color: rgb(var(--fg)); }
.srgov-tag { display: inline-block; font-size: 10px; color: var(--srgov-accent); background: var(--srgov-soft); border-radius: 999px; padding: 2px 8px; font-weight: 600; }
.srgov-desc { font-size: 12px; line-height: 1.5; color: rgb(var(--fg-muted)); margin: 10px 0 auto; }
.srgov-note {
  font-size: 11px; color: rgb(var(--fg-muted)); background: rgb(var(--muted));
  border: 1px solid rgb(var(--line)); padding: 7px 9px; border-radius: 8px; margin-top: 10px; line-height: 1.4;
}
.srgov-card-actions { display: flex; justify-content: space-between; gap: 8px; margin-top: 12px; align-items: center; }
.srgov-domain { font-size: 11px; color: rgb(var(--fg-subtle)); overflow-wrap: anywhere; }
.srgov-open {
  display: inline-flex; align-items: center; gap: 5px;
  border: 1px solid rgb(var(--line)); background: rgb(var(--muted)); color: rgb(var(--fg));
  text-decoration: none; border-radius: 8px; padding: 6px 11px; font-size: 11px; font-weight: 600;
  transition: transform .18s ease, border-color .18s ease, background .18s ease, color .18s ease; white-space: nowrap;
}
.srgov-open:hover { background: var(--srgov-accent); border-color: var(--srgov-accent); color: #fff; transform: translateY(-1px); }
.srgov-empty { grid-column: 1 / -1; padding: 24px; text-align: center; color: rgb(var(--fg-subtle)); border: 1px dashed rgb(var(--line)); border-radius: 12px; }
.srgov-disclaimer {
  font-size: 11px; line-height: 1.55; color: rgb(var(--fg-muted));
  background: rgba(59, 130, 246, 0.08); border: 1px solid rgba(59, 130, 246, 0.22);
  border-radius: 10px; padding: 11px 13px;
}

@media (max-width: 1050px) {
  .st-cards { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .srgov-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 640px) {
  .st-cards, .srgov-grid { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) {
  .st-btn, .st-metric, .srgov-head, .srgov-filter, .srgov-card, .srgov-open { transition: none !important; }
}
`;
