// "My cases" in the Practice Simulator: mock upcoming hearings to rehearse, each opening its brief and courtroom.
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, CalendarClock, Gavel, Loader2, PlugZap, TriangleAlert } from "lucide-react";
import { ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { readSpeechPath, writeSpeechPath } from "./speech";
import { DIFFICULTY_LABEL, LANGUAGE_LABEL } from "./meta";
import "./urdu.css";

// "My cases" in the Practice area. EVERYTHING HERE IS MOCK DATA (the server says so too: `mock: true`).
// The three cases are invented hearings. Real data will plug in at the three marked places below:
//   * the list of cases           <- Case Management
//   * the documents in the brief  <- Document Analysis
//   * laws and judgments          <- the knowledge base
// The screen reads only what GET /simulator/cases returns, so swapping the source changes nothing here.

const DIFFICULTY_TAG = { easy: "ds-tag-pass", medium: "ds-tag-review", hard: "ds-tag-fail" };
const LANG_KEY = "legalease.sim.language";
const readLanguage = () => {
  try {
    return localStorage.getItem(LANG_KEY) === "ur" ? "ur" : "en";
  } catch {
    return "en";
  }
};

const daysText = (n) => (n === 0 ? "Hearing today" : n === 1 ? "Hearing in 1 day" : `Hearing in ${n} days`);

export default function MyCases({ isLawyer }) {
  const navigate = useNavigate();
  const [setup, setSetup] = useState(null); // { hearing, side, stage, witness }
  const { data, isLoading, isError, error } = useQuery({ queryKey: ["sim-cases"], queryFn: simulatorApi.cases });

  const start = useMutation({
    mutationFn: simulatorApi.startHearing,
    onSuccess: (session) => navigate(ROUTES.PRACTICE_SESSION.replace(":id", session.id)),
    onError: (e) => toast.error(apiError(e, "Could not start the hearing.").message),
  });

  if (isLoading) {
    return (
      <p className="flex items-center gap-3 py-8 ds-body text-ds-text-2">
        <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Loading your cases…
      </p>
    );
  }
  if (isError || !data) {
    return (
      <p className="flex items-center gap-3 py-8 ds-body text-ds-seal" role="alert">
        <AlertCircle className="h-5 w-5" aria-hidden="true" /> {apiError(error, "Could not load your cases.").message}
      </p>
    );
  }

  const byId = Object.fromEntries(data.items.map((c) => [c.id, c]));
  const open = (hearingId, preset = {}) => {
    const c = byId[hearingId];
    setSetup({ hearing: c, side: preset.side || "a", stage: preset.stage || "called", witness: preset.witness || c.witnesses[0].id });
  };

  return (
    <section aria-labelledby="my-cases-title" data-testid="my-cases">
      <div className="flex flex-wrap items-center gap-3 mb-2">
        <h2 id="my-cases-title" className="ds-h3">My cases</h2>
        <span className="ds-tag-review" data-testid="mock-badge">Mock data</span>
      </div>
      <p className="flex items-start gap-3 mb-5 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="note">
        <TriangleAlert className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          {data.notice} The parties, courts and hearing dates are invented. Pick a case, press <strong>Prepare for hearing</strong>,
          choose your side, and rehearse the hearing in a courtroom.
        </span>
      </p>

      <ul className="divide-y divide-ds-rule border-y border-ds-rule">
        {data.items.map((c) => (
          <li key={c.id} className="py-5 grid gap-x-8 gap-y-3 lg:grid-cols-[1fr_auto] items-start" data-case={c.id}>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 mb-2">
                <span className="ds-tag-neutral">{c.case_no}</span>
                <span className={DIFFICULTY_TAG[c.difficulty]}>{DIFFICULTY_LABEL[c.difficulty]}</span>
                <span className="ds-tag-active inline-flex items-center gap-1" data-testid="hearing-in">
                  <CalendarClock className="h-4 w-4" aria-hidden="true" /> {daysText(c.next_hearing_days)}
                </span>
              </div>
              <h3 className="ds-h4">{c.title}: {c.caption}</h3>
              <p className="ds-body text-ds-text-2 mt-1">{c.summary}</p>
              <p className="ds-meta mt-2">
                {c.parties.map((p) => `${p.name} (${p.label})`).join("  versus  ")} · {c.court} · {c.judge}
              </p>
            </div>
            <button onClick={() => open(c.id)} className="ds-btn-primary lg:self-center" data-testid="prepare">
              <Gavel className="h-5 w-5" aria-hidden="true" /> Prepare for hearing
            </button>
          </li>
        ))}
      </ul>

      <div className="mt-6">
        <h3 className="ds-h4 mb-2">Quick start: the three demo hearings</h3>
        <ul className="grid gap-3 md:grid-cols-3">
          {data.demo.map((d) => (
            <li key={d.id} className="rounded-ds border border-ds-rule p-4 flex flex-col" data-demo={d.id}>
              <strong className="ds-body">{d.title}</strong>
              <p className="ds-meta mt-1 grow">{d.blurb}</p>
              <button
                onClick={() => open(d.hearing, { side: d.side, stage: d.stage, witness: d.witness })}
                className="ds-btn-secondary mt-3"
                data-testid="demo-start"
              >
                Set up this hearing
              </button>
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-6 rounded-ds border border-dashed border-ds-rule bg-ds-sheet/60 p-4" data-testid="plugins">
        <p className="ds-h4 flex items-center gap-2"><PlugZap className="h-5 w-5" aria-hidden="true" /> Where real data will plug in later</p>
        <ul className="mt-2 grid gap-2 md:grid-cols-3">
          {data.plugins.map((p) => (
            <li key={p.id} className="ds-meta">
              <span className="ds-tag-neutral !h-6 mr-2">{p.status}</span>
              <strong className="text-ds-text">{p.label}</strong> from {p.from}. {p.note}
            </li>
          ))}
        </ul>
      </div>

      {setup && (
        <SetupDialog
          setup={setup}
          setSetup={setSetup}
          data={data}
          pending={start.isPending}
          onCancel={() => setSetup(null)}
          onStart={(language) => {
            const s = setup;
            try {
              localStorage.setItem(LANG_KEY, language);
            } catch {
              /* not remembered */
            }
            start.mutate({
              hearingId: s.hearing.id, side: s.side, stage: s.stage, witnessId: s.stage === "witnesses" ? s.witness : undefined,
              strictness: s.strictness || data.default_strictness, language,
            });
          }}
          isLawyer={isLawyer}
        />
      )}
    </section>
  );
}

function SetupDialog({ setup, setSetup, data, pending, onCancel, onStart, isLawyer }) {
  const [language, setLanguage] = useState(readLanguage);
  const [path, setPath] = useState(readSpeechPath);
  const c = setup.hearing;
  const strictness = setup.strictness || data.default_strictness;
  const set = (patch) => setSetup((s) => ({ ...s, ...patch }));
  // A witness is "mine" when it is called by the side the user acts for.
  const mineFor = (w) => w.id !== "party" && w.for === setup.side;
  const oppParty = c.parties.find((p) => p.side !== setup.side);
  const options = [
    ...c.witnesses.filter((w) => w.id !== "party"),
    { id: "party", name: oppParty.name, relation: `${oppParty.label.toLowerCase()}, the opposing party`, for: oppParty.side },
  ];
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="presentation">
      <div role="dialog" aria-modal="true" aria-labelledby="setup-title" data-testid="setup"
        className="w-full max-w-xl max-h-[92vh] overflow-y-auto rounded-ds bg-ds-paper p-6 shadow-xl">
        <h3 id="setup-title" className="ds-h3">Prepare for hearing</h3>
        <p className="ds-body text-ds-text-2 mt-1">{c.title}: {c.caption} · {daysText(c.next_hearing_days)} (mock date)</p>

        <fieldset className="mt-5">
          <legend className="ds-label">You act for</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {c.parties.map((p) => (
              <Choice key={p.side} checked={setup.side === p.side} onChange={() => set({ side: p.side })} name="side" testid={`side-${p.side}`}
                title={p.name} sub={p.label} />
            ))}
          </div>
        </fieldset>

        <fieldset className="mt-5">
          <legend className="ds-label">Begin at</legend>
          <div className="grid gap-2">
            {data.stages.map((s) => (
              <Choice key={s.id} checked={setup.stage === s.id} onChange={() => set({ stage: s.id })} name="stage" testid={`stage-${s.id}`}
                title={s.label} />
            ))}
          </div>
          {setup.stage === "witnesses" && (
            <label className="block mt-3">
              <span className="ds-label">Which witness is in the box?</span>
              <select className="ds-input" value={setup.witness} onChange={(e) => set({ witness: e.target.value })} aria-label="Witness">
                {options.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}, {w.relation} {mineFor(w) ? "(your side: you examine)" : "(you cross-examine)"}
                  </option>
                ))}
              </select>
            </label>
          )}
        </fieldset>

        <fieldset className="mt-5">
          <legend className="ds-label">How strict is the judge?</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {data.strictness.map((s) => (
              <Choice key={s.id} checked={strictness === s.id} onChange={() => set({ strictness: s.id })} name="strictness" testid={`strict-${s.id}`}
                title={s.label} sub={s.id === data.default_strictness ? (isLawyer ? "default for lawyers" : "default for students") : ""} />
            ))}
          </div>
        </fieldset>

        <fieldset className="mt-5">
          <legend className="ds-label">Language of the hearing</legend>
          <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden">
            {["en", "ur"].map((l) => (
              <button key={l} type="button" onClick={() => setLanguage(l)} aria-pressed={language === l} data-testid={`lang-${l}`}
                className={`min-h-[44px] px-5 font-semibold ${language === l ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"} ${l === "ur" ? "ds-urdu-input" : ""}`}>
                {LANGUAGE_LABEL[l]}
              </button>
            ))}
          </div>
        </fieldset>

        <fieldset className="mt-5">
          <legend className="ds-label">Voice input</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            <Choice checked={path === "chrome"} onChange={() => { setPath("chrome"); writeSpeechPath("chrome"); }} name="path" testid="path-chrome"
              title="Browser microphone" sub="Chrome's own recognition (ur-PK / en-US). The fallback." />
            <Choice checked={path === "whisper"} onChange={() => { setPath("whisper"); writeSpeechPath("whisper"); }} name="path" testid="path-whisper"
              title="Server (Whisper)" sub="Records while you hold, then Whisper large-v3 transcribes; Urdu legal terms are checked." />
          </div>
        </fieldset>

        <div className="mt-6 flex flex-wrap justify-end gap-3">
          <button onClick={onCancel} className="ds-btn-secondary" type="button">Cancel</button>
          <button onClick={() => onStart(language)} disabled={pending} className="ds-btn-primary" data-testid="start-hearing" type="button">
            {pending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />} Open the case brief
          </button>
        </div>
      </div>
    </div>
  );
}

function Choice({ checked, onChange, name, title, sub, testid }) {
  return (
    <label className={`flex items-start gap-3 rounded-ds border p-3 cursor-pointer ${checked ? "border-ds-ink bg-ds-sheet" : "border-ds-rule"}`}>
      <input type="radio" name={name} checked={checked} onChange={onChange} data-testid={testid} className="mt-1" />
      <span>
        <span className="ds-body font-semibold block">{title}</span>
        {sub ? <span className="ds-meta">{sub}</span> : null}
      </span>
    </label>
  );
}
