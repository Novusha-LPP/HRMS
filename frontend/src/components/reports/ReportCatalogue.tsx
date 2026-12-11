import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { format } from "date-fns";
import { Download, Play, Printer, TableProperties } from "lucide-react";
import { reportsApi } from "../../api/reports";
import type { CatalogueColumn, CatalogueReport, CatalogueResult } from "../../api/reports";
import { EmptyState, Notice, Skeleton } from "../ui/Feedback";
import { StatusBadge } from "../ui/StatusBadge";
import { errorMessage, useToast } from "../ui/Toast";
import { useAuth } from "../../context/AuthContext";

const ACCESS: Record<string, string> = {
  "payroll.read": "payroll",
  "kyc.read": "KYC",
  "recruitment.read": "recruitment",
};

const STATUS_FIELDS = new Set([
  "status",
  "employment_state",
  "kyc_status",
  "fnf_status",
  "ot_status",
  "action",
  "correction_type",
]);

function allowed(report: CatalogueReport, permissions: string[] | undefined) {
  if (!report.requires) return true;
  const held = permissions ?? [];
  return held.includes("*") || held.includes(report.requires);
}

function show(value: unknown) {
  if (value == null || value === "") return "—";
  const text = String(value);
  if (/^\d{4}-\d{2}-\d{2}T/.test(text)) {
    const parsed = new Date(text);
    return Number.isNaN(parsed.getTime()) ? text : format(parsed, "d MMM yyyy, hh:mm a");
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    const parsed = new Date(`${text}T00:00:00`);
    return Number.isNaN(parsed.getTime()) ? text : format(parsed, "d MMM yyyy");
  }
  return text;
}

function fileBase(name: string) {
  const clean = name.replace(/[^\w.-]+/g, "_").replace(/_+/g, "_").slice(0, 80);
  return clean || "report";
}

function xml(value: unknown) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function csvCell(value: unknown) {
  const raw = value == null ? "" : String(value);
  const numeric = /^-?\d+(\.\d+)?$/.test(raw);
  const risky = /^[=+@\t\r-]/.test(raw);
  const safe = risky && !numeric ? `'${raw}` : raw;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

function saveBlob(blob: Blob, filename: string) {
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

function downloadCsv(name: string, columns: CatalogueColumn[], rows: Record<string, unknown>[]) {
  const lines = [
    columns.map((column) => csvCell(column.label)).join(","),
    ...rows.map((row) => columns.map((column) => csvCell(row[column.field])).join(",")),
  ];
  saveBlob(new Blob([`\uFEFF${lines.join("\r\n")}`], { type: "text/csv;charset=utf-8" }), `${fileBase(name)}.csv`);
}

function downloadXls(name: string, columns: CatalogueColumn[], rows: Record<string, unknown>[]) {
  const sheet = xml(fileBase(name).slice(0, 31));
  const header = columns
    .map((column) => `<Cell><Data ss:Type="String">${xml(column.label)}</Data></Cell>`)
    .join("");
  const body = rows
    .map((row) => {
      const cells = columns
        .map((column) => {
          const text = row[column.field] == null ? "" : String(row[column.field]);
          const type = /^-?\d+(\.\d+)?$/.test(text) ? "Number" : "String";
          return `<Cell><Data ss:Type="${type}">${xml(text)}</Data></Cell>`;
        })
        .join("");
      return `<Row>${cells}</Row>`;
    })
    .join("");
  const workbook = `<?xml version="1.0"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
<Worksheet ss:Name="${sheet}"><Table>
<Row>${header}</Row>
${body}
</Table></Worksheet></Workbook>`;
  saveBlob(new Blob([workbook], { type: "application/vnd.ms-excel" }), `${fileBase(name)}.xls`);
}

function printReport(name: string, columns: CatalogueColumn[], rows: Record<string, unknown>[]) {
  const popup = window.open("", "_blank");
  if (!popup) return false;
  const head = columns.map((column) => `<th>${xml(column.label)}</th>`).join("");
  const body = rows
    .map(
      (row) =>
        `<tr>${columns.map((column) => `<td>${xml(row[column.field] ?? "")}</td>`).join("")}</tr>`,
    )
    .join("");
  popup.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>${xml(name)}</title>
<style>
  body { font-family: "Segoe UI", sans-serif; color: #111; margin: 24px; }
  h1 { font-size: 18px; margin: 0 0 4px; }
  p { color: #444; font-size: 12px; margin: 0 0 16px; }
  table { border-collapse: collapse; width: 100%; font-size: 12px; }
  th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; vertical-align: top; }
  th { background: #f4f4f5; }
</style></head><body>
<h1>${xml(name)}</h1>
<p>${rows.length} record(s)</p>
<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>
</body></html>`);
  popup.document.close();
  popup.addEventListener("load", () => popup.print());
  return true;
}

export function ReportCatalogue() {
  const { user } = useAuth();
  const toast = useToast();
  const catalogue = useQuery({ queryKey: ["report-catalogue"], queryFn: reportsApi.catalogue });
  const options = useQuery({
    queryKey: ["report-catalogue-options"],
    queryFn: reportsApi.catalogueOptions,
  });
  const [key, setKey] = useState<string | null>(null);
  const [catalogueQuery, setCatalogueQuery] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [department, setDepartment] = useState("");
  const [employee, setEmployee] = useState("");
  const [designation, setDesignation] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [result, setResult] = useState<CatalogueResult | null>(null);

  const selected = useMemo(
    () => catalogue.data?.find((report) => report.key === key) ?? catalogue.data?.[0],
    [catalogue.data, key],
  );
  const canRun = !!selected && allowed(selected, user?.permissions);
  const filterKey = [selected?.key, dateFrom, dateTo, department, employee, designation, status, search].join("|");
  const filterKeyRef = useRef(filterKey);
  filterKeyRef.current = filterKey;

  useEffect(() => {
    setResult(null);
    if (selected && status && !selected.statuses.includes(status)) setStatus("");
  }, [filterKey, selected, status]);

  const run = useMutation({
    mutationFn: async () => {
      if (!selected) throw new Error("Choose a report");
      const stamp = filterKey;
      const filters = selected.filters;
      const data = await reportsApi.runCatalogue(selected.key, {
        date_from: filters.dates ? dateFrom || null : null,
        date_to: filters.dates ? dateTo || null : null,
        department: filters.department ? department || null : null,
        employment_id: filters.employee ? employee || null : null,
        designation: filters.designation ? designation || null : null,
        status: filters.status ? status || null : null,
        search: search || null,
      });
      return { data, stamp };
    },
    onSuccess: ({ data, stamp }) => {
      if (stamp === filterKeyRef.current) setResult(data);
    },
    onError: (error) => toast.error("Couldn’t run report", errorMessage(error)),
  });

  const groups = useMemo(() => {
    const query = catalogueQuery.trim().toLowerCase();
    const visible = (catalogue.data ?? []).filter(
      (report) => !query || `${report.name} ${report.category}`.toLowerCase().includes(query),
    );
    const grouped: { category: string; reports: CatalogueReport[] }[] = [];
    for (const report of visible) {
      const last = grouped[grouped.length - 1];
      if (!last || last.category !== report.category) grouped.push({ category: report.category, reports: [report] });
      else last.reports.push(report);
    }
    return grouped;
  }, [catalogue.data, catalogueQuery]);

  if (catalogue.isPending) return <Skeleton className="h-96 rounded-xl" />;
  if (catalogue.isError || !selected) {
    return (
      <Notice
        title="Couldn’t load the catalogue"
        action={<button className="btn-secondary btn-sm" onClick={() => catalogue.refetch()}>Retry</button>}
      >
        The reports API isn’t responding.
      </Notice>
    );
  }

  const viewed = result?.key === selected.key ? result : null;
  const count = viewed?.total_rows ?? 0;
  const rows = viewed?.rows ?? [];
  const columns = viewed?.columns ?? [];
  const departments = options.data?.departments ?? [];
  const designations = options.data?.designations ?? [];
  const employees = options.data?.employees ?? [];

  return (
    <div className="grid items-start gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
      <aside className="card flex flex-col p-4 lg:sticky lg:top-4 lg:max-h-[calc(100vh-6rem)]">
        <h2 className="text-sm font-semibold text-fg">Report Catalogue</h2>
        <input
          className="input mt-3"
          value={catalogueQuery}
          placeholder="Search report name/category..."
          aria-label="Search report name or category"
          onChange={(event) => setCatalogueQuery(event.target.value)}
        />
        <div className="mt-3 space-y-3 lg:min-h-0 lg:flex-1 lg:overflow-auto">
          {groups.length === 0 ? (
            <p className="px-1 text-xs text-fg-subtle">No reports match that search.</p>
          ) : (
            groups.map((group) => (
              <div key={group.category}>
                <p className="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-fg-subtle">
                  {group.category}
                </p>
                <div className="space-y-0.5">
                  {group.reports.map((report) => {
                    const active = report.key === selected.key;
                    return (
                      <button
                        key={report.key}
                        type="button"
                        aria-pressed={active}
                        className={`flex w-full rounded-lg px-2.5 py-1.5 text-left text-[13px] ${
                          active
                            ? "bg-brand-500/15 font-semibold text-fg"
                            : "text-fg-muted hover:bg-muted hover:text-fg"
                        }`}
                        onClick={() => setKey(report.key)}
                      >
                        {report.name}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))
          )}
        </div>
      </aside>

      <section className="card min-w-0">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line p-4">
          <div className="min-w-0">
            <h2 className="text-[15px] font-semibold text-fg">{selected.name}</h2>
            <p className="mt-0.5 text-xs text-fg-subtle">{count} record(s)</p>
            <p className="mt-1 max-w-2xl text-xs text-fg-muted">{selected.description}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className="btn-primary btn-sm"
              disabled={!canRun || run.isPending}
              onClick={() => run.mutate()}
            >
              <Play size={13} /> {run.isPending ? "Running…" : "View Report"}
            </button>
            <button
              type="button"
              className="btn-secondary btn-sm"
              disabled={!rows.length}
              onClick={() => downloadCsv(selected.name, columns, rows)}
            >
              <Download size={13} /> Export CSV
            </button>
            <button
              type="button"
              className="btn-secondary btn-sm"
              disabled={!rows.length}
              onClick={() => downloadXls(selected.name, columns, rows)}
            >
              <Download size={13} /> Export Excel
            </button>
            <button
              type="button"
              className="btn-secondary btn-sm"
              disabled={!rows.length}
              onClick={() => {
                if (!printReport(selected.name, columns, rows)) {
                  toast.error("Allow pop-ups to open the print view");
                }
              }}
            >
              <Printer size={13} /> Export PDF
            </button>
          </div>
        </div>

        {!canRun && (
          <p className="border-b border-line px-4 py-2 text-xs text-fg-subtle">
            You need {ACCESS[selected.requires ?? ""] ?? "extra"} access to view this report.
          </p>
        )}

        <div className="grid gap-3 border-b border-line p-4 sm:grid-cols-2 xl:grid-cols-3">
          <div>
            <label className="label" htmlFor="cat-from">Date from</label>
            <input id="cat-from" type="date" className="input" value={dateFrom} disabled={!selected.filters.dates}
              onChange={(event) => setDateFrom(event.target.value)} />
          </div>
          <div>
            <label className="label" htmlFor="cat-to">Date to</label>
            <input id="cat-to" type="date" className="input" value={dateTo} disabled={!selected.filters.dates}
              onChange={(event) => setDateTo(event.target.value)} />
          </div>
          <div>
            <label className="label" htmlFor="cat-dept">Department</label>
            <select id="cat-dept" className="input" value={department} disabled={!selected.filters.department}
              onChange={(event) => setDepartment(event.target.value)}>
              <option value="">All departments</option>
              {department && !departments.includes(department) && <option value={department}>{department}</option>}
              {departments.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="cat-emp">Employee</label>
            <select id="cat-emp" className="input" value={employee} disabled={!selected.filters.employee}
              onChange={(event) => setEmployee(event.target.value)}>
              <option value="">All employees</option>
              {employees.map((person) => (
                <option key={person.id} value={person.id}>{person.employee_number} · {person.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="cat-desig">Designation</label>
            <select id="cat-desig" className="input" value={designation} disabled={!selected.filters.designation}
              onChange={(event) => setDesignation(event.target.value)}>
              <option value="">All designations</option>
              {designation && !designations.includes(designation) && <option value={designation}>{designation}</option>}
              {designations.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="cat-status">Status</label>
            <select id="cat-status" className="input" value={status} disabled={!selected.filters.status}
              onChange={(event) => setStatus(event.target.value)}>
              <option value="">All statuses</option>
              {selected.statuses.map((item) => <option key={item} value={item}>{item.replaceAll("_", " ")}</option>)}
            </select>
          </div>
          <div className="sm:col-span-2 xl:col-span-3">
            <label className="label" htmlFor="cat-search">Search</label>
            <input id="cat-search" className="input" value={search} placeholder="Search..."
              onChange={(event) => setSearch(event.target.value)} />
          </div>
        </div>

        {viewed?.truncated && (
          <p className="px-4 py-3 text-sm text-warning">
            Showing the first {viewed.total_rows} rows. Narrow the dates or filters for a complete export.
          </p>
        )}

        {!viewed ? (
          <EmptyState icon={TableProperties} title="Preview is empty" description="Choose filters, then view the report." />
        ) : rows.length === 0 ? (
          <EmptyState icon={TableProperties} title="No matching rows" description="Try another date range or clear a filter." />
        ) : (
          <div className="max-h-[560px] overflow-auto">
            <table className="tbl">
              <thead className="sticky top-0 z-10 [&_th]:bg-muted">
                <tr>{columns.map((column) => <th key={column.field}>{column.label}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((row, index) => (
                  <tr key={index}>
                    {columns.map((column) => {
                      const value = row[column.field];
                      const badge = STATUS_FIELDS.has(column.field) && typeof value === "string" && /^[A-Z0-9_]+$/.test(value);
                      return (
                        <td key={column.field} className="whitespace-nowrap">
                          {badge ? <StatusBadge status={value} /> : show(value)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
