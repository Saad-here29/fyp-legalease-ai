import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, Lightbulb, Loader2, Mic, MicOff, Timer, TriangleAlert, Volume2, VolumeX } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { SPEAKER_LABEL, clock } from "./meta";
import { speak, stopSpeaking, useSpeechRecognition, voiceSupport } from "./speech";

// The courtroom session screen (FR-PS-02): a live transcript, a big
// push-to-talk microphone button, and a typed-answer fallback that is always
// there. The AI's reply is spoken in a voice chosen for its role (judge,
// witness, client, counsel) when the browser supports speech synthesis.

export default function SessionPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const support = voiceSupport();
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState(null);       // { message, hint }: busy, offline, ...
  const [voiceOn, setVoiceOn] = useState(support.synthesis);
  const [speaking, setSpeaking] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(null);
  const endedRef = useRef(false);
  const openingSpoken = useRef(false);
  const listRef = useRef(null);

  const key = ["sim-session", id];
  const { data: session, isLoading, isError, error } = useQuery({
    queryKey: key,
    queryFn: () => simulatorApi.session(id),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

  const speaker = session?.scenario.ai_speaker;
  const say = useCallback(
    (text) => {
      if (!voiceOn || !support.synthesis) return;
      setSpeaking(true);
      speak(text, speaker, { onEnd: () => setSpeaking(false) });
    },
    [voiceOn, support.synthesis, speaker]
  );

  // ---- the model calls
  const append = (patch, ...turns) =>
    qc.setQueryData(key, (old) => (old ? { ...old, ...patch, turns: [...old.turns, ...turns] } : old));

  const end = useMutation({
    mutationFn: () => simulatorApi.end(id),
    onSuccess: (report) => {
      qc.setQueryData(["sim-report", id], report);
      navigate(ROUTES.PRACTICE_REPORT.replace(":id", id));
    },
    onError: (e) => {
      const err = apiError(e);
      // The session is ended even if the feedback was busy: the report page retries.
      if (err.status === 503 || err.status === 502 || err.status === 409) {
        navigate(ROUTES.PRACTICE_REPORT.replace(":id", id));
      } else {
        endedRef.current = false;
        toast.error(err.message);
      }
    },
  });
  const endSession = useCallback(() => {
    if (endedRef.current) return;
    endedRef.current = true;
    stopSpeaking();
    end.mutate();
  }, [end]);

  const turn = useMutation({
    mutationFn: (text) => simulatorApi.sendTurn(id, text),
    onMutate: () => setProblem(null),
    onSuccess: (data) => {
      append({ user_turns: data.user_turns, seconds_remaining: data.seconds_remaining }, data.user_turn, data.ai_turn);
      if (data.seconds_remaining != null) setSecondsLeft(data.seconds_remaining);
      say(data.ai_turn.text);
    },
    onError: (e, text) => {
      const err = apiError(e, "Your answer could not be sent.");
      setDraft((d) => d || text);                     // nothing is lost: it goes back in the box
      if (err.code === "time_limit_reached") {
        setSecondsLeft(0);
        return;
      }
      setProblem({ message: err.status === 0 ? "The server could not be reached." : err.message,
        hint: err.status === 0 ? "Check your connection, then send again." : err.hint });
    },
  });

  const hint = useMutation({
    mutationFn: () => simulatorApi.hint(id),
    onMutate: () => setProblem(null),
    onSuccess: (data) => append({ hints_used: data.hints_used }, data.hint),
    onError: (e) => {
      const err = apiError(e, "No hint this time.");
      setProblem({ message: err.message, hint: err.hint });
    },
  });

  const submit = useCallback(
    (text) => {
      const t = (text ?? "").trim();
      if (!t || turn.isPending || end.isPending || secondsLeft === 0) return;
      stopSpeaking();
      setSpeaking(false);
      setDraft("");
      turn.mutate(t);
    },
    [turn, end.isPending, secondsLeft]
  );

  // ---- voice input: hold to talk, let go to send
  const speech = useSpeechRecognition({ onResult: (text) => submit(text) });
  const beginTalk = () => {
    stopSpeaking();
    setSpeaking(false);
    speech.start();
  };
  const endTalk = () => speech.stop();

  // ---- effects
  useEffect(() => {
    if (session && secondsLeft === null && session.seconds_remaining != null) setSecondsLeft(session.seconds_remaining);
  }, [session, secondsLeft]);

  useEffect(() => {
    if (secondsLeft === null || secondsLeft <= 0) return undefined;
    const t = setTimeout(() => setSecondsLeft((s) => (s == null ? s : s - 1)), 1000);
    return () => clearTimeout(t);
  }, [secondsLeft]);

  useEffect(() => {
    if (secondsLeft === 0 && session?.status === "active") endSession();
  }, [secondsLeft, session?.status, endSession]);

  useEffect(() => {
    if (session && !openingSpoken.current && session.turns.length === 1) {
      openingSpoken.current = true;
      say(session.turns[0].text);
    }
  }, [session, say]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [session?.turns.length, turn.isPending]);

  useEffect(() => stopSpeaking, []);

  const toggleVoice = () => {
    if (voiceOn) {
      stopSpeaking();
      setSpeaking(false);
    }
    setVoiceOn((v) => !v);
  };

  if (isLoading) {
    return (
      <AppShell title="Practice session">
        <p className="flex items-center gap-3 py-10 ds-body text-ds-text-2">
          <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" /> Opening the session…
        </p>
      </AppShell>
    );
  }
  if (isError || !session) {
    return (
      <AppShell title="Practice session">
        <p className="flex items-center gap-3 py-10 ds-body text-ds-seal" role="alert">
          <AlertCircle className="h-5 w-5" aria-hidden="true" /> {apiError(error, "This session could not be opened.").message}
        </p>
      </AppShell>
    );
  }

  const sc = session.scenario;
  const isStudent = session.flavour === "student";
  const finished = session.status !== "active";
  const waiting = turn.isPending || hint.isPending;
  const timeUp = secondsLeft === 0;
  const userTurns = session.user_turns;
  const progressPct = Math.min(100, Math.round((userTurns / session.suggested_turns) * 100));
  const aiName = SPEAKER_LABEL[sc.ai_speaker];

  return (
    <AppShell
      eyebrow={`${sc.mode_label} · ${isStudent ? "Student mode" : "Lawyer mode"}`}
      title={sc.title}
      subtitle={`You: ${sc.user_role}. The AI: ${sc.ai_role}.`}
      headerActions={
        <>
          {support.synthesis && (
            <button onClick={toggleVoice} className="ds-btn-secondary" aria-pressed={voiceOn}>
              {voiceOn ? <Volume2 className="h-5 w-5" aria-hidden="true" /> : <VolumeX className="h-5 w-5" aria-hidden="true" />}
              Voice {voiceOn ? "on" : "off"}
            </button>
          )}
          <button onClick={endSession} disabled={end.isPending || finished} className="ds-btn-secondary">
            {end.isPending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />}
            End and get feedback
          </button>
        </>
      }
    >
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_300px]">
        {/* ---------------------------------------------------------- the hearing */}
        <section aria-label="The hearing" className="min-w-0">
          <div
            ref={listRef}
            className="h-[44vh] min-h-[300px] overflow-y-auto border border-ds-rule rounded-ds bg-ds-sheet p-4 sm:p-6 space-y-4"
            aria-live="polite"
            aria-label="Transcript"
          >
            {session.turns.map((t) => (
              <TurnBubble key={t.idx} turn={t} aiName={aiName} />
            ))}
            {waiting && (
              <p className="flex items-center gap-2 ds-meta" role="status">
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                {hint.isPending ? "The coach is thinking…" : `${aiName} is replying…`}
              </p>
            )}
            {speech.listening && (
              <p className="ds-meta italic text-right" role="status">
                {speech.interim || "Listening…"}
              </p>
            )}
          </div>

          {problem && (
            <div className="mt-4 p-4 rounded-ds bg-ds-seal-tint text-ds-seal ds-body" role="alert">
              <p className="font-semibold">{problem.message}</p>
              {problem.hint && <p>{problem.hint}</p>}
            </div>
          )}
          {!support.recognition && (
            <p className="mt-4 flex items-start gap-3 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="status">
              <MicOff className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
              <span>Voice input is not available in this browser. Use Chrome or Edge for the microphone. You can type your answers below.</span>
            </p>
          )}
          {speech.error && (
            <p className="mt-4 flex items-start justify-between gap-3 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="alert">
              <span>{speech.error}</span>
              <button onClick={speech.clearError} className="ds-link shrink-0">Dismiss</button>
            </p>
          )}
          {timeUp && (
            <p className="mt-4 p-4 rounded-ds bg-ds-seal-tint text-ds-seal ds-body font-semibold" role="alert">
              Time is up. Ending the session to prepare your feedback…
            </p>
          )}

          {/* ---------------------------------------------------------- talk or type */}
          <div className="mt-6 flex flex-col items-center gap-3">
            <button
              type="button"
              disabled={!support.recognition || waiting || finished || timeUp}
              onPointerDown={(e) => {
                e.preventDefault();
                e.currentTarget.setPointerCapture?.(e.pointerId);
                beginTalk();
              }}
              onPointerUp={endTalk}
              onPointerCancel={endTalk}
              onKeyDown={(e) => {
                if ((e.key === " " || e.key === "Enter") && !e.repeat) {
                  e.preventDefault();
                  beginTalk();
                }
              }}
              onKeyUp={(e) => {
                if (e.key === " " || e.key === "Enter") {
                  e.preventDefault();
                  endTalk();
                }
              }}
              aria-pressed={speech.listening}
              aria-label="Hold to talk"
              className={`relative h-28 w-28 rounded-full flex items-center justify-center text-white select-none touch-none
                transition-colors focus-visible:outline focus-visible:outline-4 focus-visible:outline-offset-4 focus-visible:outline-ds-ink
                disabled:bg-ds-disabled disabled:text-ds-text-2 disabled:cursor-not-allowed ${
                speech.listening ? "bg-ds-seal" : "bg-ds-ink hover:bg-ds-ink-2"
              }`}
            >
              {speech.listening && <span className="absolute inset-0 rounded-full border-4 border-ds-seal/40 animate-ping" aria-hidden="true" />}
              {support.recognition ? <Mic className="h-12 w-12" strokeWidth={1.6} aria-hidden="true" /> : <MicOff className="h-12 w-12" strokeWidth={1.6} aria-hidden="true" />}
            </button>
            <p className="ds-meta" role="status">
              {!support.recognition
                ? "Microphone not available"
                : speech.listening
                  ? "Listening… let go to send"
                  : speaking
                    ? `${aiName} is speaking. Hold to talk and interrupt.`
                    : "Hold to talk (or hold Space)"}
            </p>
          </div>

          <form
            className="mt-6"
            onSubmit={(e) => {
              e.preventDefault();
              submit(draft);
            }}
          >
            <label htmlFor="typed-answer" className="ds-label">Or type your answer</label>
            <div className="flex flex-col sm:flex-row gap-3">
              <textarea
                id="typed-answer"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    submit(draft);
                  }
                }}
                rows={2}
                maxLength={1500}
                placeholder="Press Enter to send. Courtroom answers are short."
                disabled={finished || timeUp}
                className="ds-input py-3 min-h-[76px] resize-y"
              />
              <button type="submit" disabled={!draft.trim() || waiting || finished || timeUp} className="ds-btn-primary sm:self-end">
                {turn.isPending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />}
                Send
              </button>
            </div>
          </form>
        </section>

        {/* ---------------------------------------------------------- side panel */}
        <aside aria-label="The case" className="space-y-8">
          {session.time_limit_seconds != null && (
            <div className="ds-section">
              <p className="ds-eyebrow mb-2">Time limit</p>
              <p className={`ds-figure flex items-center gap-3 ${secondsLeft != null && secondsLeft <= 60 ? "text-ds-seal" : ""}`}>
                <Timer className="h-8 w-8" aria-hidden="true" />
                <span aria-live="off">{clock(secondsLeft ?? session.seconds_remaining)}</span>
              </p>
            </div>
          )}

          <div className="ds-section">
            <p className="ds-eyebrow mb-2">Progress</p>
            <p className="ds-body">
              {userTurns} {userTurns === 1 ? "answer" : "answers"} · aim for {session.suggested_turns} or more
            </p>
            <div className="mt-2 h-2 rounded-full bg-ds-rule" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progressPct} aria-label="Answers given">
              <div className="h-2 rounded-full bg-ds-ink" style={{ width: `${progressPct}%` }} />
            </div>
          </div>

          {isStudent && (
            <div className="ds-section">
              <p className="ds-eyebrow mb-2">Coach</p>
              <button
                onClick={() => hint.mutate()}
                disabled={waiting || finished || session.hints_used >= session.hint_limit}
                className="ds-btn-secondary w-full"
              >
                <Lightbulb className="h-5 w-5" aria-hidden="true" />
                Coach hint ({Math.max(0, session.hint_limit - session.hints_used)} left)
              </button>
              <p className="ds-meta mt-2">A hint points to a technique. It never gives the answer.</p>
            </div>
          )}

          <div className="ds-section">
            <p className="ds-eyebrow mb-2">The case</p>
            <ul className="space-y-2 ds-body list-disc pl-5">
              {sc.facts.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
          </div>

          <div className="ds-section">
            <p className="ds-eyebrow mb-2">Your goals</p>
            <ul className="space-y-1 ds-body list-disc pl-5">
              {sc.learning_goals.map((g) => (
                <li key={g}>{g}</li>
              ))}
            </ul>
          </div>

          <p className="flex items-start gap-2 ds-meta">
            <TriangleAlert className="h-4 w-4 mt-0.5 shrink-0" aria-hidden="true" />
            <span>{sc.review_status}. The AI plays this role from a script of invented facts.</span>
          </p>
        </aside>
      </div>
    </AppShell>
  );
}

function TurnBubble({ turn, aiName }) {
  if (turn.speaker === "coach") {
    return (
      <div className="mx-auto max-w-[90%] p-3 rounded-ds bg-ds-review-tint text-ds-review ds-body">
        <p className="ds-eyebrow text-ds-review">Coach hint</p>
        <p>{turn.text}</p>
      </div>
    );
  }
  const mine = turn.speaker === "user";
  return (
    <div className={`flex ${mine ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[88%] px-4 py-3 rounded-ds ${mine ? "bg-ds-ink text-white" : "bg-ds-paper border border-ds-rule text-ds-text"}`}>
        <p className={`ds-eyebrow ${mine ? "text-white/70" : ""}`}>{mine ? "You" : aiName}</p>
        <p className="ds-body whitespace-pre-wrap" style={mine ? { color: "inherit" } : undefined}>{turn.text}</p>
      </div>
    </div>
  );
}
