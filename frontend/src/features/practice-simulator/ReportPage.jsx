// Practice Simulator report page: the AI's rubric scores and comments for a finished session, with an option to try again.
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, Bot, Loader2 } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { BAND_TAG, CRITERIA_ORDER, SPEAKER_LABEL, clock, isUrdu } from "./meta";
import "./urdu.css";

// The feedback report (FR-PS-03): five rubric scores, each with a comment and
// the user's own words, then what to improve. The AI wrote the scores, and the
// page says so.

export default function ReportPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ["sim-report", id],
    queryFn: () => simulatorApi.report(id),
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

  const again = useMutation({
    mutationFn: () => simulatorApi.start({ scenarioId: data.scenario.id, language: data.session.language }),
    onSuccess: (s) => navigate(ROUTES.PRACTICE_SESSION.replace(":id", s.id)),
    onError: (e) => toast.error(apiError(e, "Could not start a new session.").message),
  });

  if (isLoading || isFetching) {
    return (
      <AppShell title="Feedback report">
        <p className="flex items-center gap-3 py-10 ds-body text-ds-text-2" role="status">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Marking your session against the rubric…
        </p>
      </AppShell>
    );
  }
  if (isError) {
    const err = apiError(error, "The report could not be loaded.");
    return (
      <AppShell title="Feedback report">
        <div className="py-8 ds-body" role="alert">
          <p className="flex items-center gap-3 text-ds-seal font-semibold">
            <AlertCircle className="h-5 w-5" aria-hidden="true" /> {err.message}
          </p>
          {err.hint && <p className="mt-1 text-ds-text-2">{err.hint}</p>}
          <div className="mt-5 flex gap-3">
            {err.code === "session_active" ? (
              <Link to={ROUTES.PRACTICE_SESSION.replace(":id", id)} className="ds-btn-secondary">Back to the session</Link>
            ) : (
              <button onClick={() => refetch()} className="ds-btn-secondary">Try again</button>
            )}
            <Link to={ROUTES.PRACTICE} className="ds-link self-center">Scenario library</Link>
          </div>
        </div>
      </AppShell>
    );
  }

  const { report, scenario, session, transcript, expected } = data;
  const nameOf = (t) => (t.speaker === "user"
    ? (t.participant ? `Lawyer ${t.participant.toUpperCase()}` : "You")
    : SPEAKER_LABEL[t.persona || scenario.ai_speaker]);

  return (
    <AppShell
      eyebrow={`Feedback · ${scenario.mode_label}`}
      title={scenario.title}
      subtitle={session.hotseat ? "Two lawyers, one laptop: each lawyer is scored separately." : `You played: ${scenario.user_role}.`}
      headerActions={
        <button onClick={() => again.mutate()} disabled={again.isPending} className="ds-btn-primary">
          {again.isPending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />}
          Practise again
        </button>
      }
    >
      <p className="flex items-start gap-3 mb-8 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="note">
        <Bot className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          <strong>AI-generated feedback.</strong> {data.disclaimer} The scenario is mock data, to be reviewed by a lawyer.
          {session.language === "ur" && " This session was in Urdu; the feedback is written in English and quotes your own Urdu words."}
        </span>
      </p>

      {session.hotseat ? (
        <div className="grid gap-10 xl:grid-cols-2" data-testid="hotseat-reports">
          {data.participants.map((p) => (
            <section key={p.id} aria-label={`${p.label} feedback`} className="min-w-0 rounded-ds border border-ds-rule p-5">
              <h2 className="ds-h3">{p.label}</h2>
              <p className="ds-meta mb-4">{p.role}</p>
              {data.reports?.[p.id] ? (
                <ReportBody report={data.reports[p.id]} />
              ) : (
                <p className="ds-body text-ds-text-2">{p.label} did not speak, so there is nothing to score.</p>
              )}
            </section>
          ))}
        </div>
      ) : !report ? (
        <p className="ds-body text-ds-text-2 py-6">{data.note}</p>
      ) : (
        <ReportBody report={report} />
      )}

      {expected && (
        <section className="ds-section mt-10" aria-label="What a strong session covers">
          <h2 className="ds-h3 mb-2">What a strong session would have covered</h2>
          <p className="ds-meta mb-4">
            The marker&apos;s guide for this scenario, shown now that the session is over. It is mock data: the laws
            are listed for a later, grounded version and have not been checked by a lawyer.
          </p>
          <div className="grid gap-10 md:grid-cols-3">
            <ListBlock title="Issues to raise" items={expected.expected_points.issues_to_raise} />
            <ListBlock title="Questions to ask" items={expected.expected_points.questions_to_ask} />
            <ListBlock title="Laws to cite (unchecked)" items={expected.expected_points.laws_to_cite} />
          </div>
        </section>
      )}

      <details className="ds-section mt-10">
        <summary className="ds-h4 cursor-pointer">Transcript ({transcript.length} lines)</summary>
        <ul className="mt-4 space-y-3">
          {transcript.map((t) => (
            <li key={t.idx} className={`ds-body ${isUrdu(t.text) ? "ds-urdu" : ""}`} dir={isUrdu(t.text) ? "rtl" : undefined}>
              <span className="font-semibold">{nameOf(t)}:</span> {t.text}
            </li>
          ))}
        </ul>
      </details>

      <p className="mt-10 flex flex-wrap gap-6">
        <Link to={ROUTES.PRACTICE_PROGRESS} className="ds-link">See my progress</Link>
        <Link to={ROUTES.PRACTICE} className="ds-link">Scenario library</Link>
        <span className="ds-meta">{session.user_turns} answers saved with this report.</span>
      </p>
    </AppShell>
  );
}

function ListBlock({ title, items }) {
  return (
    <section>
      <h2 className="ds-h4 mb-3 border-t-2 border-ds-ink pt-4">{title}</h2>
      {items?.length ? (
        <ul className="space-y-2 ds-body list-disc pl-5">
          {items.map((i) => (
            <li key={i}>{i}</li>
          ))}
        </ul>
      ) : (
        <p className="ds-body text-ds-text-2">Nothing listed.</p>
      )}
    </section>
  );
}

function Stat({ label, value }) {
  return (
    <div>
      <dt className="ds-meta">{label}</dt>
      <dd className="ds-h3 tabular-nums">{value}</dd>
    </div>
  );
}

// The overall score, the five criteria with the user's own words, and the lists: one lawyer's report.
function ReportBody({ report }) {
  return (
    <>
      <section className="ds-section grid gap-6 sm:grid-cols-[auto_1fr] items-start">
        <div>
          <p className="ds-eyebrow mb-2">Overall</p>
          <p className="ds-figure">
            {Math.round(report.overall)}<span className="text-ds-text-2 text-[24px]"> / 100</span>
          </p>
          <span className={`${BAND_TAG[report.band]} mt-3`}>{report.band}</span>
        </div>
        <div>
          <p className="ds-eyebrow mb-2">In short</p>
          <p className="ds-body">{report.summary}</p>
          {report.stats.short_session && (
            <p className="ds-meta mt-2">This was a short session ({report.stats.user_turns} answers), so the scores are less reliable.</p>
          )}
          {report.stats.over_time && (
            <p className="ds-meta mt-2">You went over the time limit of {clock(report.stats.time_limit_seconds)}.</p>
          )}
        </div>
      </section>

      <section className="ds-section mt-10" aria-label="Scores by criterion">
        <h2 className="ds-h3 mb-2">Scores by criterion</h2>
        <ul>
          {CRITERIA_ORDER.map((k) => {
            const c = report.criteria[k];
            if (!c) return null;
            return (
              <li key={k} className="ds-row">
                <div className="flex items-baseline justify-between gap-4">
                  <p className="ds-h4">{c.label} <span className="ds-meta font-normal">weight {Math.round(c.weight * 100)}%</span></p>
                  <p className="ds-body font-semibold tabular-nums">{c.score == null ? "Not scored" : `${c.score} / 10`}</p>
                </div>
                <div className="mt-2 h-2 rounded-full bg-ds-rule" role="img" aria-label={`${c.label}: ${c.score ?? "not scored"} out of 10`}>
                  <div className="h-2 rounded-full bg-ds-ink" style={{ width: `${(c.score ?? 0) * 10}%` }} />
                </div>
                {c.comment && <p className="ds-body mt-3">{c.comment}</p>}
                {c.quote && (
                  <blockquote className="mt-2 pl-4 border-l-2 border-ds-seal ds-body text-ds-text-2">
                    <span className="ds-meta block">Your words</span>
                    <span className={isUrdu(c.quote) ? "ds-urdu block" : ""} dir={isUrdu(c.quote) ? "rtl" : undefined}>“{c.quote}”</span>
                  </blockquote>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      <div className="grid gap-10 md:grid-cols-3 mt-10">
        <ListBlock title="What went well" items={report.strengths} />
        <ListBlock title="What to improve" items={report.improvements} />
        <ListBlock title="What you did not find" items={report.missed_points} />
      </div>

      <section className="ds-section mt-10" aria-label="Session facts">
        <dl className="grid grid-cols-2 sm:grid-cols-4 gap-6">
          <Stat label="Answers" value={report.stats.user_turns} />
          <Stat label="Words per answer" value={report.stats.avg_words} />
          <Stat label="Coach hints" value={report.stats.hints_used} />
          <Stat label="Duration" value={report.stats.duration_seconds != null ? clock(report.stats.duration_seconds) : "–"} />
        </dl>
      </section>
    </>
  );
}
