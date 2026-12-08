// Practice Simulator home: the mock family-law scenario library with filters; starting a scenario opens a session.
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, Clock, Loader2, Search, TriangleAlert, Users, Wifi } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { useAuthStore } from "@/store/authStore";
import { ROLES, ROUTES } from "@/constants";
import MyCases from "./MyCases";
import { simulatorApi, apiError } from "./api";
import { DIFFICULTY_LABEL, LANGUAGE_LABEL, SPEAKER_LABEL, TOPIC_LABEL } from "./meta";
import "./urdu.css";

// Practice Simulator: the family-law scenario library (FR-PS-01). Design system
// v1, same structure as the Cases page: a ruled filter bar, then ruled rows.
// Every scenario is invented mock data and says so.

const DIFFICULTY_TAG = { easy: "ds-tag-pass", medium: "ds-tag-review", hard: "ds-tag-fail" };
const LANG_KEY = "legalease.sim.language";
const readLanguage = () => {
  try {
    return localStorage.getItem(LANG_KEY) === "ur" ? "ur" : "en";
  } catch {
    return "en";
  }
};

export default function SimulatorPage() {
  const { user } = useAuthStore();
  const navigate = useNavigate();
  const isLawyer = user?.role === ROLES.LAWYER;
  const [topic, setTopic] = useState("");
  const [mode, setMode] = useState("");
  const [difficulty, setDifficulty] = useState("");
  const [q, setQ] = useState("");
  const [language, setLanguage] = useState(readLanguage);

  const chooseLanguage = (value) => {
    setLanguage(value);
    try {
      localStorage.setItem(LANG_KEY, value);
    } catch {
      /* the choice is simply not remembered */
    }
  };

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["sim-scenarios", topic, mode, difficulty, q],
    queryFn: () => simulatorApi.scenarios({ topic, mode, difficulty, q }),
    placeholderData: (prev) => prev,
  });

  const start = useMutation({
    mutationFn: simulatorApi.start,
    onSuccess: (session) => navigate(ROUTES.PRACTICE_SESSION.replace(":id", session.id)),
    onError: (e) => toast.error(apiError(e, "Could not start the session.").message),
  });

  const items = data?.items || [];

  return (
    <AppShell
      title="Practice Simulator"
      subtitle={
        isLawyer
          ? "Family law. Lawyer mode: a hostile witness, a judge who interrupts, and a time limit."
          : "Family law. Student mode: a patient AI, and a coach hint when you are stuck."
      }
      headerActions={
        <Link to={ROUTES.PRACTICE_PROGRESS} className="ds-btn-secondary">
          My progress
        </Link>
      }
    >
      <p className="flex items-start gap-3 mb-8 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="note">
        <TriangleAlert className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          <strong>Mock data, to be reviewed by a lawyer.</strong> Every scenario here is invented for practice. The AI
          plays the other side from a file of facts; it does not look up the law yet, it is not a lawyer, and its
          scores are a learning aid.
        </span>
      </p>

      <MyCases isLawyer={isLawyer} />

      <details className="mt-10" data-testid="earlier-drills">
        <summary className="ds-h3 cursor-pointer">Earlier drills and interviews</summary>
        <p className="ds-meta mt-2 mb-4">
          These are the first practice scenarios: single questioning drills and client interviews. They are not
          full courtroom rehearsals and are not part of the demo path.
        </p>
      <div className="flex flex-wrap items-end gap-x-4 gap-y-3 pb-5 border-b border-ds-rule">
        <FilterSelect label="Topic" value={topic} onChange={setTopic}
          options={(data?.topics || []).map((t) => [t.id, t.label])} all="All topics" />
        <FilterSelect label="Mode" value={mode} onChange={setMode}
          options={(data?.modes || []).map((m) => [m.id, m.label])} all="All modes" />
        <FilterSelect label="Difficulty" value={difficulty} onChange={setDifficulty}
          options={Object.entries(DIFFICULTY_LABEL)} all="Any difficulty" />
        <label className="relative flex-1 min-w-[220px]">
          <span className="sr-only">Search scenarios</span>
          <Search className="absolute left-4 top-1/2 -translate-y-1/2 h-5 w-5 text-ds-text-2" aria-hidden="true" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by title or role" className="ds-input pl-12" />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 py-5 border-b border-ds-rule" role="group" aria-label="Conversation language">
        <span className="ds-label mb-0">Conversation language</span>
        <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden">
          {["en", "ur"].map((l) => (
            <button
              key={l}
              type="button"
              onClick={() => chooseLanguage(l)}
              aria-pressed={language === l}
              className={`min-h-[44px] px-5 font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-ds-ink ${
                language === l ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"
              } ${l === "ur" ? "ds-urdu-input" : ""}`}
            >
              {LANGUAGE_LABEL[l]}
            </button>
          ))}
        </div>
        <span className="ds-meta">
          {language === "ur"
            ? "The AI answers in simple spoken Urdu. Voice input and the AI's voice depend on your browser; feedback is in English."
            : "The AI answers in English."}
        </span>
      </div>

      <div className="grid gap-4 py-5 border-b border-ds-rule md:grid-cols-2">
        <p className="flex items-start gap-3 ds-body">
          <Users className="h-5 w-5 mt-0.5 shrink-0 text-ds-ink" aria-hidden="true" />
          <span>
            <strong>Two lawyers, one laptop.</strong> On any hearing scenario, two people can take turns as Lawyer A
            and Lawyer B, each with their own button. One AI judge answers both, and each lawyer gets separate feedback.
          </span>
        </p>
        <div className="flex items-start gap-3 rounded-ds border border-dashed border-ds-rule bg-ds-sheet/60 p-3" aria-disabled="true" data-testid="coming-next">
          <Wifi className="h-5 w-5 mt-0.5 shrink-0 text-ds-text-2" aria-hidden="true" />
          <div>
            <span className="ds-tag-neutral !h-6 mb-1">Coming next</span>
            <p className="ds-body">Play with a partner on another device.</p>
            <p className="ds-meta">Not built yet. Today both lawyers share one laptop.</p>
          </div>
        </div>
      </div>

      {isLoading && (
        <p className="flex items-center gap-3 py-10 ds-body text-ds-text-2">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Loading scenarios…
        </p>
      )}
      {isError && (
        <p className="flex items-center gap-3 py-10 ds-body text-ds-seal" role="alert">
          <AlertCircle className="h-5 w-5" aria-hidden="true" /> {apiError(error, "Could not load the scenarios.").message}
        </p>
      )}
      {!isLoading && !isError && items.length === 0 && (
        <p className="py-10 ds-body text-ds-text-2">No scenario matches these filters.</p>
      )}

      <ul className="divide-y divide-ds-rule">
        {items.map((s) => (
          <li key={s.id} className="py-6 grid gap-x-8 gap-y-4 lg:grid-cols-[1fr_auto] items-start">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 mb-3">
                <span className="ds-tag-neutral">{TOPIC_LABEL[s.topic] || s.topic_label}</span>
                <span className="ds-tag-neutral">{s.mode_label}</span>
                <span className={DIFFICULTY_TAG[s.difficulty]}>{DIFFICULTY_LABEL[s.difficulty]}</span>
                {isLawyer && (
                  <span className="ds-tag-neutral">
                    <Clock className="h-4 w-4" aria-hidden="true" /> {s.time_limit_minutes} min limit
                  </span>
                )}
              </div>
              <h2 className="ds-h4">{s.title}</h2>
              <p className="ds-body text-ds-text-2 mt-1">{s.summary}</p>
              <p className="ds-meta mt-3">
                You play: <span className="text-ds-text">{s.user_role}</span> · The AI plays:{" "}
                <span className="text-ds-text">{s.ai_role}</span> ({SPEAKER_LABEL[s.ai_speaker]} voice)
              </p>
              <p className="ds-meta mt-1">Goals: {s.learning_goals.join(" · ")}</p>
            </div>
            <div className="flex flex-col gap-2 lg:self-center">
              <button
                onClick={() => start.mutate({ scenarioId: s.id, language })}
                disabled={start.isPending}
                className="ds-btn-secondary"
              >
                {start.isPending && start.variables?.scenarioId === s.id && !start.variables?.hotseat ? (
                  <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
                ) : null}
                Start practice ({language === "ur" ? "اردو" : "English"})
              </button>
              {s.hotseat_available && (
                <button
                  onClick={() => start.mutate({ scenarioId: s.id, language, hotseat: true })}
                  disabled={start.isPending}
                  className="ds-btn-secondary"
                  data-testid="start-hotseat"
                >
                  {start.isPending && start.variables?.scenarioId === s.id && start.variables?.hotseat ? (
                    <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Users className="h-5 w-5" aria-hidden="true" />
                  )}
                  Two lawyers, one laptop
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
      </details>
    </AppShell>
  );
}

function FilterSelect({ label, value, onChange, options, all }) {
  return (
    <label className="w-full sm:w-[190px]">
      <span className="sr-only">{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)} className="ds-input" aria-label={label}>
        <option value="">{all}</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>{l}</option>
        ))}
      </select>
    </label>
  );
}
