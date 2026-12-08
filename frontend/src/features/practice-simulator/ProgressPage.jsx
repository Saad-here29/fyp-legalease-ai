// Practice Simulator progress page: the user's score trend, average rubric scores and latest sessions.
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Loader2 } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { useAuthStore } from "@/store/authStore";
import { ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { BAND_TAG, CRITERIA_ORDER, DIFFICULTY_LABEL, TOPIC_LABEL, fmtWhen } from "./meta";

// Progress per student (FR-PS-04), from /students/{id}/progress: a line chart
// of overall scores, the five criteria averaged, and the latest sessions.

export default function ProgressPage() {
  const { user } = useAuthStore();
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["sim-progress", user?.id],
    queryFn: () => simulatorApi.progress(user.id),
    enabled: !!user?.id,
  });

  return (
    <AppShell
      title="My progress"
      subtitle="Every session you finish and the AI has marked. Scores are a learning aid."
      headerActions={<Link to={ROUTES.PRACTICE} className="ds-btn-primary">Practise a scenario</Link>}
    >
      {isLoading && (
        <p className="flex items-center gap-3 py-10 ds-body text-ds-text-2">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Loading your progress…
        </p>
      )}
      {isError && (
        <p className="flex items-center gap-3 py-10 ds-body text-ds-seal" role="alert">
          <AlertCircle className="h-5 w-5" aria-hidden="true" /> {apiError(error, "Progress could not be loaded.").message}
        </p>
      )}
      {data && data.sessions_completed === 0 && (
        <div className="py-10 ds-body">
          <p>You have not finished a session yet.</p>
          <p className="text-ds-text-2 mt-1">Pick a scenario, answer at least a few times, then end the session to get feedback.</p>
          <Link to={ROUTES.PRACTICE} className="ds-link mt-4 inline-block">Open the scenario library</Link>
        </div>
      )}
      {data && data.sessions_completed > 0 && <Body p={data} />}
    </AppShell>
  );
}

function Body({ p }) {
  const labels = p.labels;
  const weakest = p.weakest_criterion && labels[p.weakest_criterion];
  return (
    <>
      <section className="ds-section">
        <dl className="grid grid-cols-2 lg:grid-cols-4 gap-6">
          <Stat label="Sessions finished" value={p.sessions_completed} />
          <Stat label="Average score" value={p.average_overall == null ? "–" : `${p.average_overall}`} suffix="/ 100" />
          <Stat label="Best score" value={p.best_overall == null ? "–" : `${p.best_overall}`} suffix="/ 100" />
          <Stat label="Minutes practised" value={p.minutes_practised} />
        </dl>
        <p className="ds-body mt-6 text-ds-text-2">
          {p.scenarios_tried} of {p.scenarios_total} scenarios tried.
          {weakest && <> Your weakest criterion so far is <strong className="text-ds-text">{weakest}</strong>.</>}
          {p.change_first3_to_last3 != null && (
            <> Your last three sessions average {Math.abs(p.change_first3_to_last3)} points {p.change_first3_to_last3 >= 0 ? "above" : "below"} your first three.</>
          )}
        </p>
      </section>

      <section className="ds-section mt-10" aria-label="Score over time">
        <h2 className="ds-h3 mb-4">Score over time</h2>
        <TrendChart points={p.trend} />
      </section>

      <div className="grid gap-10 md:grid-cols-2 mt-10">
        <section aria-label="Average by criterion">
          <h2 className="ds-h4 mb-4 border-t-2 border-ds-ink pt-4">Average by criterion (out of 10)</h2>
          <ul className="space-y-4">
            {CRITERIA_ORDER.filter((k) => p.criteria_average[k] != null).map((k) => (
              <Bar key={k} label={labels[k]} value={p.criteria_average[k]} max={10} text={`${p.criteria_average[k]}`}
                accent={k === p.weakest_criterion} />
            ))}
          </ul>
        </section>
        <section aria-label="Average by topic">
          <h2 className="ds-h4 mb-4 border-t-2 border-ds-ink pt-4">Average by topic (out of 100)</h2>
          <ul className="space-y-4">
            {Object.entries(p.by_topic).map(([k, v]) => (
              <Bar key={k} label={TOPIC_LABEL[k] || k} value={v} max={100} text={`${v}`} />
            ))}
          </ul>
        </section>
      </div>

      <section className="ds-section mt-10" aria-label="Recent sessions">
        <h2 className="ds-h3 mb-2">Recent sessions</h2>
        <ul>
          {p.recent.map((s) => (
            <li key={s.id} className="ds-row flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
              <div className="min-w-0">
                <p className="ds-h4">{s.title}</p>
                <p className="ds-meta">
                  {TOPIC_LABEL[s.topic] || s.topic} · {DIFFICULTY_LABEL[s.difficulty]} · {fmtWhen(s.ended_at)}
                </p>
              </div>
              <div className="flex items-center gap-4">
                {s.overall != null && <span className={BAND_TAG[bandOf(s.overall)]}>{Math.round(s.overall)}</span>}
                <Link to={ROUTES.PRACTICE_REPORT.replace(":id", s.id)} className="ds-link">Open report</Link>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}

const bandOf = (n) => (n >= 80 ? "Strong" : n >= 60 ? "Good" : n >= 40 ? "Developing" : "Needs work");

function Stat({ label, value, suffix }) {
  return (
    <div>
      <dt className="ds-meta">{label}</dt>
      <dd className="ds-figure">
        {value}
        {suffix && <span className="text-ds-text-2 text-[18px]"> {suffix}</span>}
      </dd>
    </div>
  );
}

function Bar({ label, value, max, text, accent }) {
  return (
    <li>
      <div className="flex justify-between ds-body">
        <span>{label}</span>
        <span className="tabular-nums font-semibold">{text}</span>
      </div>
      <div className="mt-1 h-2 rounded-full bg-ds-rule" role="img" aria-label={`${label}: ${text} out of ${max}`}>
        <div className={`h-2 rounded-full ${accent ? "bg-ds-seal" : "bg-ds-ink"}`} style={{ width: `${Math.max(0, Math.min(100, (value / max) * 100))}%` }} />
      </div>
    </li>
  );
}

// A plain SVG line chart: no chart library. y is 0-100, x is the order of sessions.
function TrendChart({ points }) {
  if (!points.length) return <p className="ds-body text-ds-text-2">No scored sessions yet.</p>;
  const W = 640;
  const H = 220;
  const pad = { l: 36, r: 16, t: 12, b: 28 };
  const x = (i) => (points.length === 1 ? (pad.l + W - pad.r) / 2 : pad.l + (i * (W - pad.l - pad.r)) / (points.length - 1));
  const y = (v) => pad.t + ((100 - v) * (H - pad.t - pad.b)) / 100;
  const line = points.map((p, i) => `${x(i)},${y(p.overall)}`).join(" ");
  return (
    <figure>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto text-ds-ink" role="img"
        aria-label={`Overall score for each of your last ${points.length} scored sessions`}>
        {[0, 25, 50, 75, 100].map((g) => (
          <g key={g}>
            <line x1={pad.l} x2={W - pad.r} y1={y(g)} y2={y(g)} className="stroke-ds-rule" strokeWidth="1" />
            <text x={pad.l - 8} y={y(g) + 4} textAnchor="end" className="fill-ds-text-2" fontSize="11">{g}</text>
          </g>
        ))}
        {points.length > 1 && <polyline points={line} fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinejoin="round" />}
        {points.map((p, i) => (
          <g key={p.id}>
            <circle cx={x(i)} cy={y(p.overall)} r="5" className="fill-ds-seal" />
            <title>{`${p.title}: ${Math.round(p.overall)}`}</title>
            <text x={x(i)} y={H - 8} textAnchor="middle" className="fill-ds-text-2" fontSize="11">{i + 1}</text>
          </g>
        ))}
      </svg>
      <figcaption className="ds-meta mt-2">Session number on the bottom, overall score (0 to 100) on the left. Hover a dot for the scenario.</figcaption>
    </figure>
  );
}
