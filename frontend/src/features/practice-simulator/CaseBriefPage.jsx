// Practise a real case's next hearing (lawyers): build or view the case brief, upload missing documents, then start the courtroom.
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, FileWarning, Gavel, Loader2, RefreshCw, Scale, TriangleAlert, Upload } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { ROUTES } from "@/constants";
import { casesApi } from "@/features/case-management/api";
import { documentsApi } from "@/features/document-analysis/api";
import { useUploadTypes } from "@/features/document-analysis/useUploadTypes";
import { simulatorApi, apiError } from "./api";
import { LANGUAGE_LABEL } from "./meta";
import "./urdu.css";

// Practise the next hearing of a REAL case (assigned lawyer only). The server builds one brief per case
// from the case fields, the documents' text, the lawyer's notes and the family-law sections retrieved for
// the case, and caches it. This page shows the brief, lists the documents a case of this type usually
// needs and that are missing (each with an upload button that attaches to this case), and starts the
// courtroom from the brief.

const NOTES_MAX = 2000;
const NOTE = "Practice feedback, not legal advice.";

export default function CaseBriefPage() {
  const { caseId } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const caseQuery = useQuery({ queryKey: ["case", caseId], queryFn: () => casesApi.get(caseId) });
  const briefQuery = useQuery({
    queryKey: ["case-brief", caseId],
    // No brief yet is a normal state (404), not an error.
    queryFn: () => simulatorApi.caseBrief(caseId).catch((e) => (e?.response?.status === 404 ? null : Promise.reject(e))),
    retry: false,
  });
  const [mySide, setMySide] = useState("petitioner");
  const [notes, setNotes] = useState("");
  const [strictness, setStrictness] = useState("strict");
  const [language, setLanguage] = useState("en");
  const saved = briefQuery.data;

  useEffect(() => {
    if (saved) {
      setMySide(saved.my_side);
      setNotes(saved.notes || "");
    }
  }, [saved]);

  const build = useMutation({
    mutationFn: (refresh) => simulatorApi.buildCaseBrief({ caseId, mySide, notes, refresh }),
    onSuccess: (data) => {
      qc.setQueryData(["case-brief", caseId], data);
      toast.success(data.cached ? "Nothing changed: the saved brief is shown." : "The brief is ready.");
    },
    onError: (e) => {
      const err = apiError(e, "Could not build the brief.");
      toast.error(err.message, { description: err.hint });
    },
  });

  const start = useMutation({
    mutationFn: () => simulatorApi.startCaseHearing(caseId, { strictness, language }),
    onSuccess: (session) => navigate(ROUTES.PRACTICE_SESSION.replace(":id", session.id)),
    onError: (e) => {
      const err = apiError(e, "Could not start the hearing.");
      toast.error(err.message, { description: err.hint });
    },
  });

  const { accept } = useUploadTypes();
  const upload = useMutation({
    mutationFn: (file) => documentsApi.upload(file, { caseId }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["case-brief", caseId] });
      qc.invalidateQueries({ queryKey: ["case-documents", caseId] });
      toast.success("Document added to this case.", { description: "Press 'Rebuild the brief' to use its text." });
    },
    onError: (e) => toast.error(apiError(e, "Upload failed.").message),
  });

  const c = caseQuery.data;
  const breadcrumb = (
    <Link to={ROUTES.CASE_DETAIL.replace(":id", caseId)} className="ds-link font-medium">
      {c?.title || "Case"}
    </Link>
  );

  if (caseQuery.isLoading || briefQuery.isLoading) {
    return (
      <AppShell eyebrow={breadcrumb} title="Practise this hearing">
        <p className="flex items-center gap-3 ds-body text-ds-text-2">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Loading…
        </p>
      </AppShell>
    );
  }
  if (caseQuery.isError || briefQuery.isError) {
    const err = apiError(caseQuery.error || briefQuery.error, "Could not load this case.");
    return (
      <AppShell eyebrow={breadcrumb} title="Practise this hearing">
        <p className="flex items-start gap-2 ds-body text-ds-seal" role="alert">
          <AlertCircle className="h-5 w-5 shrink-0 mt-0.5" aria-hidden="true" /> {err.message}
        </p>
      </AppShell>
    );
  }

  const b = saved?.brief;
  const changed = saved && (saved.my_side !== mySide || (saved.notes || "") !== notes.trim());

  return (
    <AppShell eyebrow={breadcrumb} title="Practise this hearing" subtitle={c?.case_number || undefined}>
      <p className="flex items-start gap-3 mb-8 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body max-w-4xl" role="note"
        data-testid="practice-note">
        <TriangleAlert className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          <strong>{NOTE}</strong> The brief is written by an AI model from this case&apos;s fields, its documents and your
          notes. Check every fact and law before you rely on it.
        </span>
      </p>

      <section aria-labelledby="prepare" className="max-w-4xl">
        <h2 id="prepare" className="ds-h3">Prepare the brief</h2>
        <fieldset className="mt-4">
          <legend className="ds-label">You act for</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {[["petitioner", c?.petitioner], ["respondent", c?.respondent]].map(([side, name]) => (
              <label key={side}
                className={`flex items-start gap-3 rounded-ds border p-3 cursor-pointer ${mySide === side ? "border-ds-ink bg-ds-sheet" : "border-ds-rule"}`}>
                <input type="radio" name="my-side" checked={mySide === side} onChange={() => setMySide(side)} className="mt-1"
                  data-testid={`side-${side}`} />
                <span>
                  <span className="ds-body font-semibold block capitalize">{side}</span>
                  <span className="ds-meta">{name || "Name not set on the case"}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        <label className="block mt-5" htmlFor="brief-notes">
          <span className="ds-label">Notes from earlier hearings, or what the client told you (optional)</span>
        </label>
        <textarea id="brief-notes" className="ds-input min-h-[120px]" maxLength={NOTES_MAX} value={notes}
          onChange={(e) => setNotes(e.target.value)} placeholder="For example: at the last hearing the judge asked about the dower receipts." />
        <p className="ds-meta mt-1">{notes.length} / {NOTES_MAX} characters</p>

        <div className="mt-4 flex flex-wrap gap-3">
          <button type="button" className="ds-btn-primary" disabled={build.isPending} onClick={() => build.mutate(false)}
            data-testid="build-brief">
            {build.isPending ? <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> : <Scale className="h-5 w-5" aria-hidden="true" />}
            {saved ? (changed ? "Update the brief" : "Check for changes") : "Build the brief"}
          </button>
          {saved && (
            <button type="button" className="ds-btn-secondary" disabled={build.isPending} onClick={() => build.mutate(true)}>
              <RefreshCw className="h-5 w-5" aria-hidden="true" /> Rebuild the brief
            </button>
          )}
        </div>
      </section>

      {saved && (
        <MissingDocuments items={saved.missing_documents} accept={accept} busy={upload.isPending} onFile={(f) => upload.mutate(f)} />
      )}

      {b && (
        <>
          <section aria-labelledby="brief" className="mt-12 max-w-5xl" data-testid="case-brief-real">
            <h2 id="brief" className="ds-h3">Hearing brief</h2>
            <p className="ds-body mt-2">{b.summary}</p>
            <p className="ds-meta mt-1">
              Made from: {saved.documents_used.length ? saved.documents_used.join(", ") : "the case fields only (no document text)"}
              {saved.created_at ? ` · ${new Date(saved.created_at).toLocaleString("en-GB")}` : ""}
            </p>
            <div className="grid gap-8 mt-6 lg:grid-cols-2">
              <List title="Facts" items={b.facts} />
              <List title="Issues" items={b.issues} />
              <List title="My arguments" items={b.my_arguments} />
              <div>
                <h3 className="ds-h4">Likely opposing theory</h3>
                <p className="ds-body mt-2">{b.opposing_theory || "Not stated."}</p>
                <ul className="mt-2 space-y-1 ds-body list-disc pl-5">{b.opposing_points.map((p) => <li key={p}>{p}</li>)}</ul>
              </div>
              <List title="Weak spots to expect" items={b.weak_spots} />
              <div>
                <h3 className="ds-h4">Witnesses</h3>
                {b.witnesses.length === 0 ? <p className="ds-body text-ds-text-2 mt-2">None named.</p> : (
                  <ul className="mt-2 space-y-2 ds-body">
                    {b.witnesses.map((w) => (
                      <li key={w.name}><strong>{w.name}</strong>, {w.relation} <span className="ds-meta">({w.side === "mine" ? "your side" : "other side"})</span>
                        {w.expected_evidence && <span className="block ds-meta">{w.expected_evidence}</span>}</li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
            <div className="mt-8">
              <h3 className="ds-h4">Applicable laws</h3>
              {b.applicable_laws.length === 0 ? (
                <p className="ds-body text-ds-text-2 mt-2">No law section from the knowledge base was matched to this brief. The judge will cite none.</p>
              ) : (
                <ul className="mt-2 space-y-3" data-testid="brief-laws">
                  {b.applicable_laws.map((l) => (
                    <li key={l.citation} className="border-l-2 border-ds-rule pl-4">
                      <p className="ds-body font-semibold">{l.citation}</p>
                      {l.point && <p className="ds-body">{l.point}</p>}
                      <details className="mt-1"><summary className="ds-meta cursor-pointer">Section text</summary>
                        <p className="ds-meta mt-1 whitespace-pre-wrap">{l.text}</p></details>
                    </li>
                  ))}
                </ul>
              )}
              <p className="ds-meta mt-2">Citations are copied from the knowledge base, not written by the model.</p>
            </div>
          </section>

          <section aria-labelledby="start" className="mt-12 max-w-4xl">
            <h2 id="start" className="ds-h3">Start the hearing</h2>
            <div className="mt-4 flex flex-wrap items-end gap-4">
              <label>
                <span className="ds-label">How strict is the judge?</span>
                <select className="ds-input" value={strictness} onChange={(e) => setStrictness(e.target.value)} aria-label="Strictness">
                  <option value="gentle">Gentle</option>
                  <option value="standard">Standard</option>
                  <option value="strict">Strict</option>
                </select>
              </label>
              <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden" role="group" aria-label="Language of the hearing">
                {["en", "ur"].map((l) => (
                  <button key={l} type="button" onClick={() => setLanguage(l)} aria-pressed={language === l}
                    className={`min-h-[44px] px-5 font-semibold ${language === l ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"} ${l === "ur" ? "ds-urdu-input" : ""}`}>
                    {LANGUAGE_LABEL[l]}
                  </button>
                ))}
              </div>
              <button type="button" className="ds-btn-primary" disabled={start.isPending || changed} onClick={() => start.mutate()}
                data-testid="start-case-hearing">
                {start.isPending ? <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> : <Gavel className="h-5 w-5" aria-hidden="true" />}
                Start the hearing from this brief
              </button>
            </div>
            {changed && <p className="ds-meta mt-2">You changed your side or notes. Update the brief first.</p>}
            <p className="ds-meta mt-3">{NOTE}</p>
          </section>
        </>
      )}
    </AppShell>
  );
}

function List({ title, items }) {
  return (
    <div>
      <h3 className="ds-h4">{title}</h3>
      {items.length === 0 ? <p className="ds-body text-ds-text-2 mt-2">Not stated.</p> : (
        <ul className="mt-2 space-y-1 ds-body list-disc pl-5">{items.map((x) => <li key={x}>{x}</li>)}</ul>
      )}
    </div>
  );
}

function MissingDocuments({ items, accept, busy, onFile }) {
  return (
    <section aria-labelledby="missing" className="mt-12 max-w-4xl" data-testid="missing-documents">
      <h2 id="missing" className="ds-h3 flex items-center gap-2"><FileWarning className="h-6 w-6" aria-hidden="true" /> Documents that may be missing</h2>
      {items.length === 0 ? (
        <p className="ds-body text-ds-text-2 mt-2">Every document usually needed for this type of case seems to be on file.</p>
      ) : (
        <>
          <p className="ds-meta mt-1">Checked by file name and text, so a document may be on file under another name.</p>
          <ul className="mt-3 divide-y divide-ds-rule border-y border-ds-rule">
            {items.map((m) => (
              <li key={m.label} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <span className="ds-body">{m.label}</span>
                <label className={`ds-btn-secondary cursor-pointer ${busy ? "pointer-events-none opacity-70" : ""}`}>
                  <input type="file" accept={accept} className="sr-only" disabled={busy}
                    onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
                  {busy ? <Loader2 className="h-5 w-5 animate-spin" aria-label="Uploading" /> : <><Upload className="h-5 w-5" aria-hidden="true" /> Upload</>}
                </label>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
