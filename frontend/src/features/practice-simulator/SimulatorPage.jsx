import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, Clock, Loader2, Search, TriangleAlert } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { useAuthStore } from "@/store/authStore";
import { ROLES, ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { AREA_LABEL, DIFFICULTY_LABEL, SPEAKER_LABEL } from "./meta";

// Practice Simulator: the scenario library (FR-PS-01). Design system v1, same
// structure as the Cases page: a ruled filter bar, then ruled rows.
// Every scenario is invented mock data and says so.

const DIFFICULTY_TAG = { easy: "ds-tag-pass", medium: "ds-tag-review", hard: "ds-tag-fail" };

export default function SimulatorPage() {
  const { user } = useAuthStore();
  const navigate = useNavigate();
  const isLawyer = user?.role === ROLES.LAWYER;
  const [area, setArea] = useState("");
  const [mode, setMode] = useState("");
  const [difficulty, setDifficulty] = useState("");
  const [q, setQ] = useState("");

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["sim-scenarios", area, mode, difficulty, q],
    queryFn: () => simulatorApi.scenarios({ area, mode, difficulty, q }),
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
          ? "Lawyer mode: a hostile witness, a judge who interrupts, and a time limit."
          : "Student mode: a patient AI, and a coach hint when you are stuck."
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
          plays the other side from a script of facts; it is not a lawyer, and its scores are a learning aid.
        </span>
      </p>

      <div className="flex flex-wrap items-end gap-x-4 gap-y-3 pb-5 border-b border-ds-rule">
        <FilterSelect label="Area" value={area} onChange={setArea}
          options={Object.entries(AREA_LABEL).map(([v, l]) => [v, l])} all="All areas" />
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
                <span className="ds-tag-neutral">{AREA_LABEL[s.area]}</span>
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
            <button
              onClick={() => start.mutate(s.id)}
              disabled={start.isPending}
              className="ds-btn-secondary lg:self-center"
            >
              {start.isPending && start.variables === s.id ? (
                <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
              ) : null}
              Start practice
            </button>
          </li>
        ))}
      </ul>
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
