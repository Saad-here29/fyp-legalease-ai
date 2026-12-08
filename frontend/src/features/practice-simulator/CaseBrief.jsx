// Case brief shown before a simulated hearing: facts, documents, goals and who is in court; "Begin the hearing" starts it.
import { FileText, Gavel, Loader2, Target, TriangleAlert, UserRound } from "lucide-react";
import { LANGUAGE_LABEL } from "./meta";
import "./urdu.css";

// The case brief, shown BEFORE the court sits: what my client told me, the documents I hold, my goals, and
// who will be in the room. The user is the advocate and already has the facts, so nothing here is hidden
// from them. What the AI's side knows (the opposing party's and the witnesses' hidden facts) never reaches
// this screen. Pressing "Begin the hearing" is also the click that lets the browser play sound.

export default function CaseBrief({ session, language, onBegin, onLanguage, pending }) {
  const h = session.hearing;
  const b = h.brief;
  const cast = h.cast;
  const stageText = { my_response: "from the case being called", witnesses: "at the witness examination", final_arguments: "at final arguments" }[h.stage];
  return (
    <div className="max-w-5xl" data-testid="case-brief">
      <p className="ds-meta">{b.court} · {b.case_no}</p>
      <h1 className="ds-h2">{session.scenario.title}: {h.caption}</h1>
      <p className="ds-body text-ds-text-2 mt-1">{b.summary}</p>
      <p className="flex items-start gap-3 mt-4 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="note">
        <TriangleAlert className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          {session.scenario.real_case
            ? "Your real case, from its hearing brief. Practice feedback, not legal advice. You act as the advocate; the AI plays everyone else."
            : "Mock case. All names, papers and facts are invented. You act as the advocate; the AI plays everyone else."}
        </span>
      </p>

      <div className="grid gap-8 mt-8 lg:grid-cols-2">
        <section aria-labelledby="told" className="ds-section">
          <h2 id="told" className="ds-h4 flex items-center gap-2"><UserRound className="h-5 w-5" aria-hidden="true" /> What my client told me</h2>
          <p className="ds-meta mb-2">{b.client.name}, {b.client.label.toLowerCase()}</p>
          <ul className="space-y-2 ds-body list-disc pl-5" data-testid="brief-account">
            {b.account.map((a) => <li key={a}>{a}</li>)}
          </ul>
        </section>

        <section aria-labelledby="docs" className="ds-section">
          <h2 id="docs" className="ds-h4 flex items-center gap-2"><FileText className="h-5 w-5" aria-hidden="true" /> The documents I hold</h2>
          <ul className="mt-2 space-y-2 ds-body list-disc pl-5" data-testid="brief-docs">
            {b.documents.map((d) => <li key={d}>{d}</li>)}
          </ul>
          <p className="ds-meta mt-2">
            {session.scenario.real_case ? "The case documents the brief was made from." : "Mock list. Real case documents will come from Document Analysis later."}
          </p>
        </section>

        <section aria-labelledby="goals" className="ds-section">
          <h2 id="goals" className="ds-h4 flex items-center gap-2"><Target className="h-5 w-5" aria-hidden="true" /> My goals</h2>
          <ul className="mt-2 space-y-2 ds-body list-disc pl-5" data-testid="brief-goals">
            {b.goals.map((g) => <li key={g}>{g}</li>)}
          </ul>
        </section>

        <section aria-labelledby="theirs" className="ds-section">
          <h2 id="theirs" className="ds-h4">The other side&apos;s case, as pleaded</h2>
          <p className="ds-body mt-2">{b.their_claim}</p>
          <p className="ds-meta mt-3">Expect these weak spots on your side:</p>
          <ul className="space-y-1 ds-body list-disc pl-5">
            {b.weak_spots_to_expect.map((w) => <li key={w}>{w}</li>)}
          </ul>
        </section>
      </div>

      <section aria-labelledby="who" className="mt-8 ds-section">
        <h2 id="who" className="ds-h4">Who is in the room</h2>
        <ul className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3 ds-body" data-testid="cast">
          <li><strong>{cast.judge.name}</strong> <span className="ds-meta">judge (AI)</span></li>
          <li><strong>Court reader</strong> <span className="ds-meta">scripted announcer</span></li>
          <li><strong>{cast.opposing_counsel.name}</strong> <span className="ds-meta">opposing counsel (AI)</span></li>
          <li><strong>{cast.opposing_party.name}</strong> <span className="ds-meta">{cast.opposing_party.label.toLowerCase()}, opposing party (AI)</span></li>
          <li><strong>{cast.my_client.name}</strong> <span className="ds-meta">my client, at my table (silent)</span></li>
          {cast.witnesses.filter((w) => w.id !== "party").map((w) => (
            <li key={w.id}><strong>{w.name}</strong> <span className="ds-meta">{w.relation}, witness (AI)</span></li>
          ))}
        </ul>
        <p className="ds-meta mt-3">
          The judge is {h.strictness}. The hearing starts {stageText}. Each person speaks in their own voice.
        </p>
      </section>

      <div className="mt-8 flex flex-wrap items-center gap-4">
        <button onClick={onBegin} className="ds-btn-primary" data-testid="begin-hearing" type="button">
          <Gavel className="h-5 w-5" aria-hidden="true" /> Begin the hearing
        </button>
        <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden" role="group" aria-label="Conversation language">
          {["en", "ur"].map((l) => (
            <button key={l} type="button" onClick={() => onLanguage(l)} disabled={pending} aria-pressed={language === l}
              className={`min-h-[44px] px-5 font-semibold ${language === l ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"} ${l === "ur" ? "ds-urdu-input" : ""}`}>
              {LANGUAGE_LABEL[l]}
            </button>
          ))}
        </div>
        {pending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />}
      </div>
    </div>
  );
}
