import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { kycApi, DOCUMENT_TYPE_LABELS } from "../../api/kyc";
import type { DocumentType, KycDocument } from "../../api/kyc";
import { payrollApi } from "../../api/payroll";
import type { BreakupLine } from "../../api/payroll";
import { personnelActionsApi } from "../../api/people";
import { inr } from "../../lib/money";
import { errorMessage, useToast } from "../ui/Toast";

/** Letter names the master spec lists. KYC stores the ones it knows; the rest are filed as Other with this title. */
const LETTER_CHOICES: { label: string; type: DocumentType }[] = [
  { label: "Offer", type: "OTHER" },
  { label: "Appointment", type: "OTHER" },
  { label: "Increment", type: "OTHER" },
  { label: "Confirmation", type: "OTHER" },
  { label: "Promotion", type: "OTHER" },
  { label: "Transfer", type: "OTHER" },
  { label: "Warning", type: "OTHER" },
  { label: "Resignation", type: "OTHER" },
  { label: "Relieving", type: "EXPERIENCE_LETTER" },
  { label: "Experience Letter", type: "EXPERIENCE_LETTER" },
  { label: "ID Proof", type: "AADHAAR_FRONT" },
  { label: "Address Proof", type: "ADDRESS_PROOF" },
  { label: "Education Certificate", type: "EDUCATION_CERT" },
  { label: "Other", type: "OTHER" },
];

function moneyLine(lines: BreakupLine[] | undefined, match: (line: BreakupLine) => boolean) {
  const hit = lines?.find(match);
  return hit ? inr(hit.monthly) : "—";
}

function Field({ label, value }: { label: string; value?: string | null }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] uppercase tracking-wide text-fg-subtle">{label}</dt>
      <dd className="mt-0.5 truncate text-[13px] font-medium text-fg">{value?.trim() ? value : "—"}</dd>
    </div>
  );
}

export function PersonalContactSection({ employmentId, employeeNumber, name, email, dateOfBirth, gender }: {
  employmentId: string;
  employeeNumber: string;
  name: string;
  email?: string;
  dateOfBirth?: string;
  gender?: string;
}) {
  const kyc = useQuery({
    queryKey: ["kyc", employmentId],
    queryFn: () => kycApi.getEmployeeKyc(employmentId),
  });
  const rec = kyc.data;
  const emergency = [rec?.emergency_contact_name, rec?.emergency_contact_relation, rec?.emergency_contact_phone]
    .filter(Boolean)
    .join(" · ");
  return (
    <section>
      <dl className="grid gap-4 sm:grid-cols-2">
        <Field label="Employee ID" value={employeeNumber} />
        <Field label="Full name" value={name} />
        <Field label="Date of birth" value={dateOfBirth ? format(new Date(`${dateOfBirth}T00:00:00`), "d MMM yyyy") : null} />
        <Field label="Gender" value={gender} />
        <Field label="Official email" value={email} />
        <Field label="Address" value={rec?.current_address || rec?.permanent_address} />
        <Field label="Emergency contact" value={emergency || null} />
        <Field label="Blood group" value={rec?.blood_group} />
        <Field label="Father / spouse" value={rec?.father_or_spouse_name} />
      </dl>
      {kyc.isPending && <p className="mt-3 text-xs text-fg-subtle">Loading contact details…</p>}
      {kyc.isError && <p className="mt-3 text-xs text-danger">{errorMessage(kyc.error)}</p>}
    </section>
  );
}

export function LifecycleSection({ employmentId, company, department, designation, manager, location, stage, hireDate, state }: {
  employmentId: string;
  company?: string;
  department?: string;
  designation?: string;
  manager?: string;
  location?: string;
  stage?: string;
  hireDate: string;
  state: string;
}) {
  const actions = useQuery({
    queryKey: ["personnel-actions", employmentId],
    queryFn: () => personnelActionsApi.list(employmentId),
  });
  const applied = (actions.data ?? []).filter((a) => a.status === "APPLIED");
  const confirm = applied.find((a) => a.type === "CONFIRM");
  const notice = applied.find((a) => a.type === "PLACE_ON_NOTICE");
  const separation = applied.find((a) => a.type === "SEPARATION");
  const probation = state === "PROBATION" ? "On probation" : confirm ? "Confirmed" : state === "SEPARATED" ? "Exited" : "—";
  return (
    <section>
      <dl className="grid gap-4 sm:grid-cols-2">
        <Field label="Company" value={company} />
        <Field label="Department" value={department} />
        <Field label="Designation" value={designation} />
        <Field label="Reporting manager" value={manager} />
        <Field label="Location" value={location} />
        <Field label="Employment type" value={stage} />
        <Field label="Joining date" value={format(new Date(hireDate), "d MMM yyyy")} />
        <Field label="Probation status" value={probation} />
        <Field label="Confirmation date" value={confirm ? format(new Date(confirm.effective_date), "d MMM yyyy") : null} />
        <Field label="Notice start" value={notice ? format(new Date(notice.effective_date), "d MMM yyyy") : null} />
        <Field label="Last working day" value={notice?.changes?.expected_last_working_day || separation?.changes?.last_working_day || null} />
        <Field label="Exit date" value={separation ? format(new Date(separation.effective_date), "d MMM yyyy") : null} />
        <Field label="Exit reason" value={separation?.reason_code} />
      </dl>
      {actions.isError && <p className="mt-3 text-xs text-danger">{errorMessage(actions.error)}</p>}
    </section>
  );
}

export function SalarySection({ employmentId, canRead }: { employmentId: string; canRead: boolean }) {
  const comp = useQuery({
    queryKey: ["payroll", "compensation", employmentId],
    queryFn: () => payrollApi.compensation(employmentId),
    enabled: canRead,
  });
  if (!canRead) return <p className="text-sm text-fg-subtle">Salary is visible to payroll users.</p>;
  if (comp.isPending) return <p className="text-xs text-fg-subtle">Loading salary…</p>;
  if (comp.isError) return <p className="text-xs text-danger">{errorMessage(comp.error)}</p>;
  const current = comp.data?.current;
  const lines = comp.data?.breakup?.lines;
  const basic = moneyLine(lines, (l) => /basic/i.test(l.code) || /basic/i.test(l.name));
  const hra = moneyLine(lines, (l) => /hra/i.test(l.code) || /hra/i.test(l.name));
  const other = (lines ?? [])
    .filter((l) => l.kind === "EARNING" && !/basic|hra/i.test(l.code) && !/basic|hra/i.test(l.name))
    .reduce((sum, l) => sum + Number(l.monthly || 0), 0);
  const history = comp.data?.history ?? [];
  return (
    <section className="space-y-4">
      <dl className="grid gap-4 sm:grid-cols-2">
        <Field label="Current annual CTC" value={current?.annual_ctc != null ? inr(current.annual_ctc) : "Not set"} />
        <Field label="Monthly gross" value={comp.data?.breakup ? inr(comp.data.breakup.gross) : "—"} />
        <Field label="Basic" value={basic} />
        <Field label="HRA" value={hra} />
        <Field label="Other allowances" value={lines ? inr(other) : "—"} />
        <Field label="Effective from" value={current ? format(new Date(`${current.effective_from}T00:00:00`), "d MMM yyyy") : null} />
      </dl>
      <div className="overflow-x-auto">
        <table className="tbl">
          <thead>
            <tr>
              <th>Effective date</th>
              <th>Revised CTC</th>
              <th>Remarks</th>
            </tr>
          </thead>
          <tbody>
            {history.length === 0 ? (
              <tr><td colSpan={3} className="text-fg-subtle">No salary history yet.</td></tr>
            ) : history.map((h, i) => (
              <tr key={h.id}>
                <td className="whitespace-nowrap">{format(new Date(`${h.effective_from}T00:00:00`), "d MMM yyyy")}</td>
                <td className="tabular-nums">{h.annual_ctc != null ? inr(h.annual_ctc) : "—"}</td>
                <td>{h.reason || h.note || (i === history.length - 1 ? "Opening" : "Revision")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-fg-subtle">Revisions are recorded when payroll is assigned. Use Revise payroll to add one.</p>
    </section>
  );
}

export function DocumentsSection({ employmentId, canVerify }: { employmentId: string; canVerify: boolean }) {
  const qc = useQueryClient();
  const toast = useToast();
  const fileRef = useRef<HTMLInputElement>(null);
  const [choice, setChoice] = useState(LETTER_CHOICES[0].label);
  const [uploading, setUploading] = useState(false);
  const kyc = useQuery({
    queryKey: ["kyc", employmentId],
    queryFn: () => kycApi.getEmployeeKyc(employmentId),
  });
  const verify = useMutation({
    mutationFn: ({ doc, status }: { doc: KycDocument; status: "VERIFIED" | "REJECTED" }) =>
      kycApi.verifyDocument(doc.id, { status }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["kyc", employmentId] });
      toast.success("Document updated");
    },
    onError: (e) => toast.error("Couldn't update the document", errorMessage(e)),
  });

  const upload = async (file: File) => {
    const picked = LETTER_CHOICES.find((c) => c.label === choice) ?? LETTER_CHOICES[LETTER_CHOICES.length - 1];
    setUploading(true);
    try {
      await kycApi.uploadEmployeeDocument(employmentId, file, picked.type, picked.label);
      await qc.invalidateQueries({ queryKey: ["kyc", employmentId] });
      toast.success("Document uploaded");
    } catch (e) {
      toast.error("Couldn't upload the document", errorMessage(e));
    } finally {
      setUploading(false);
    }
  };

  const docs = kyc.data?.documents ?? [];
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <select className="input sm:w-56" value={choice} onChange={(e) => setChoice(e.target.value)} aria-label="Document type">
          {LETTER_CHOICES.map((c) => <option key={c.label}>{c.label}</option>)}
        </select>
        <button type="button" className="btn-secondary btn-sm" disabled={uploading} onClick={() => fileRef.current?.click()}>
          {uploading ? "Uploading…" : "Upload document"}
        </button>
        <input
          ref={fileRef}
          type="file"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void upload(file);
          }}
        />
      </div>
      {kyc.isPending ? <p className="text-xs text-fg-subtle">Loading documents…</p> : (
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead>
              <tr>
                <th>Document</th>
                <th>Uploaded</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {docs.length === 0 ? (
                <tr><td colSpan={4} className="text-fg-subtle">No documents yet.</td></tr>
              ) : docs.map((d) => (
                <tr key={d.id}>
                  <td>
                    <p className="font-medium text-fg">{d.document_title || DOCUMENT_TYPE_LABELS[d.document_type]}</p>
                    {d.comments && <p className="text-xs text-fg-subtle">{d.comments}</p>}
                  </td>
                  <td className="whitespace-nowrap">{format(new Date(d.uploaded_at), "d MMM yyyy")}</td>
                  <td>{d.status === "VERIFIED" ? "Approved" : d.status === "REJECTED" ? "Rejected" : "Pending"}</td>
                  <td className="whitespace-nowrap text-right">
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => {
                        kycApi.fetchDocumentBlob(d.download_url)
                          .then(({ url }) => window.open(url, "_blank", "noopener"))
                          .catch((e) => toast.error("Couldn't open the file", errorMessage(e)));
                      }}
                    >
                      Open
                    </button>
                    {canVerify && d.status === "PENDING" && (
                      <>
                        <button type="button" className="btn-ghost btn-sm" disabled={verify.isPending} onClick={() => verify.mutate({ doc: d, status: "VERIFIED" })}>Approve</button>
                        <button type="button" className="btn-ghost btn-sm text-danger" disabled={verify.isPending} onClick={() => verify.mutate({ doc: d, status: "REJECTED" })}>Reject</button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
