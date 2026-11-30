import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, FileText, Gavel as GavelIcon, Lightbulb, Loader2, Mic, MicOff } from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { LANGUAGE_LABEL, SPEAKER_LABEL, clock, isUrdu } from "./meta";
import { playLine, stopAudio } from "./voiceplayer";
import SettingsMenu from "./SettingsMenu";
import SideTabs from "./SideTabs";
import { Mixed, dirProps } from "./bidi";
import {
  onVoicesChanged, readSpeechPath, speak, stopSpeaking, useSpeechInput, voiceSupport, writeSpeechPath,
} from "./speech";
import CourtroomScene from "./courtroom/CourtroomScene";
import CaseBrief from "./CaseBrief";
import StageBar from "./StageBar";
import { seatForPersona } from "./courtroom/seats";
import { isOrder, playGavel } from "./courtroom/gavel";
import "./urdu.css";

// The courtroom session screen (FR-PS-02). A scene shows who is speaking; below it are the live
// transcript, a big push-to-talk button, a box where what the microphone heard can be corrected
// before anything is sent, an Objection button, and the exhibits. In two-lawyer mode there are two
// of each (Lawyer A and Lawyer B) and the one AI is the judge.

const READER = {
  en: (title) => `All rise. The court is in session: ${title}.`,
  ur: () => "سب کھڑے ہو جائیں۔ عدالت کی کارروائی شروع ہوتی ہے۔",
};
const READER_TIME_UP = { en: "Time is up.", ur: "وقت ختم ہو گیا ہے۔" };
// A client interview is held in chambers: no court reader, no "all rise", no gavel.
const CHAMBERS = { en: "Interview in chambers. Your client is waiting.", ur: "چیمبر میں ملاقات۔ آپ کا موکل انتظار کر رہا ہے۔" };
const OBJECTION = { en: "Objection, My Lady. ", ur: "اعتراض جناب عالی۔ " };
// Server voices need a gender per role: the scenario says it for the person the AI plays; the court's own
// officers have fixed voices (the hearing redesign sets these per case).
const genderFor = (persona, aiGender) =>
  persona === "judge" ? "f" : persona === "reader" ? "f" : persona === "counsel" ? "m" : aiGender === "f" ? "f" : "m";
const PREPARE_MS = 15000;                                   // the longest a line waits for its audio
const FLAG = { sound: "legalease.sim.sound", projector: "legalease.sim.projector" };

const readFlag = (key, fallback) => {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v === "1";
  } catch {
    return fallback;
  }
};
const writeFlag = (key, value) => {
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {
    /* the choice is simply not remembered */
  }
};

// Exhibits: the documents and the evidence in the case file, lettered A, B, C ...
const exhibitsOf = (file) =>
  [...(file?.documents || []), ...(file?.evidence || [])].map((text, i) => ({ letter: String.fromCharCode(65 + (i % 26)), text }));

export default function SessionPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const support = voiceSupport();
  const [drafts, setDrafts] = useState({ a: "", b: "" });
  const [heard, setHeard] = useState({ a: false, b: false });   // a box holds dictated words not yet checked
  const [problem, setProblem] = useState(null);                 // { message, hint }: busy, offline, ...
  const [voiceOn, setVoiceOn] = useState(support.synthesis);
  const [soundOn, setSoundOn] = useState(() => readFlag(FLAG.sound, true));
  const [projector, setProjector] = useState(() => readFlag(FLAG.projector, false));
  const [speaking, setSpeaking] = useState(false);
  const [held, setHeld] = useState(() => new Set());           // AI lines not shown yet: each appears when its audio starts
  const [ttsNotice, setTtsNotice] = useState("");                // plain message when the server voice failed
  const [stage, setStage] = useState(null);                     // { seat, label, text }: who speaks now
  const [gavelKey, setGavelKey] = useState(0);
  const [secondsLeft, setSecondsLeft] = useState(null);
  const [tick, setTick] = useState(0);
  const [fullscreen, setFullscreen] = useState(false);
  const [speechPath, setSpeechPath] = useState(readSpeechPath);   // "chrome" or "whisper"
  const [corrections, setCorrections] = useState([]);           // what the glossary fixed in the last transcript
  const [begun, setBegun] = useState(false);                    // hearings: the case brief has been read, the court sits
  const [, setVoicesVersion] = useState(0);
  const endedRef = useRef(false);
  const openingSpoken = useRef(false);
  const queueToken = useRef(0);
  const stageTimer = useRef(null);
  const listRef = useRef(null);
  const sceneRef = useRef(null);
  const boxRefs = useRef({ a: null, b: null });

  const key = ["sim-session", id];
  const { data: session, isLoading, isError, error } = useQuery({
    queryKey: key,
    queryFn: () => simulatorApi.session(id),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

  const language = session?.language || "en";
  const hotseat = Boolean(session?.hotseat);
  const speaker = session?.scenario.ai_speaker;
  const hearingInfo = session?.hearing || null;

  // Browsers fill their voice list late; re-render when it changes.
  useEffect(() => onVoicesChanged(() => setVoicesVersion((v) => v + 1)), []);
  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    const on = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", on);
    return () => document.removeEventListener("fullscreenchange", on);
  }, []);

  // ---- who speaks: a queue of lines. A line appears (on its seat, as a subtitle and in the transcript) only when
  // its audio starts playing. While the audio is being prepared the seat shows "X is speaking...". If the audio
  // fails, or takes more than PREPARE_MS, the text is shown anyway and the screen says so.
  const reveal = useCallback((idx) => {
    if (idx == null) return;
    setHeld((prev) => {
      if (!prev.has(idx)) return prev;
      const next = new Set(prev);
      next.delete(idx);
      return next;
    });
  }, []);
  const cancelQueue = useCallback(() => {
    queueToken.current += 1;
    clearTimeout(stageTimer.current);
    setHeld((prev) => (prev.size ? new Set() : prev));          // whatever was waiting is shown at once
  }, []);

  const announce = useCallback(
    (items) => {
      queueToken.current += 1;
      const token = queueToken.current;
      clearTimeout(stageTimer.current);
      setHeld(new Set(items.map((i) => i.idx).filter((x) => x != null)));
      const step = (n) => {
        if (token !== queueToken.current) return;
        if (n >= items.length) {
          setSpeaking(false);
          setHeld(new Set());
          stageTimer.current = setTimeout(() => token === queueToken.current && setStage(null), 1600);
          return;
        }
        const it = items[n];
        let moved = false;
        let failed = false;
        const next = () => {
          if (moved) return;
          moved = true;
          clearTimeout(stageTimer.current);
          step(n + 1);
        };
        const showText = () => {
          reveal(it.idx);
          setStage({ seat: it.seat, label: it.label, text: it.text });
          if (it.gavel && soundOn && playGavel()) setGavelKey((k) => k + 1);
        };
        const dwell = Math.max(1800, 45 * it.text.length);
        if (!(voiceOn && it.voice)) {
          setSpeaking(false);
          showText();
          stageTimer.current = setTimeout(next, dwell);
          return;
        }
        setSpeaking(false);
        setStage({ seat: it.seat, label: it.label, text: "", preparing: true });     // "X is speaking..."
        const fail = (why) => {
          if (failed || moved || token !== queueToken.current) return;
          failed = true;
          clearTimeout(stageTimer.current);
          stopAudio();
          showText();
          const spoke = support.synthesis && speak(it.text, it.voice, { language, onEnd: next });
          setTtsNotice(spoke ? `${why} The text is shown, read by the browser's own voice.` : `${why} The text is shown without sound.`);
          setSpeaking(Boolean(spoke));
          stageTimer.current = setTimeout(next, spoke ? 20000 : dwell);
        };
        stageTimer.current = setTimeout(() => fail("The server voice is taking too long."), PREPARE_MS);
        playLine(
          { text: it.text, language, role: it.voice, gender: it.gender || "m" },
          {
            onStart: () => {
              if (failed || token !== queueToken.current) return;
              clearTimeout(stageTimer.current);
              showText();
              setSpeaking(true);
              setTtsNotice("");
            },
          }
        ).then((res) => {
          if (token !== queueToken.current || moved || failed) return;
          if (res.ok) {
            setSpeaking(false);
            if (res.reason === "ended") next();
            return;
          }
          fail(res.reason === "blocked"
            ? "The browser blocked sound until you click on the page."
            : "The server voice could not be reached.");
        });
      };
      step(0);
    },
    [soundOn, voiceOn, support.synthesis, language, reveal]
  );

  const linesFor = useCallback(
    (turns) =>
      turns
        .filter((t) => t?.text)
        .map((t) => {
          const persona = t.persona || speaker;
          const inHearing = Boolean(session?.hearing);
          return {
            seat: seatForPersona(persona),
            label: (inHearing && t.name) || SPEAKER_LABEL[persona],
            text: t.text,
            idx: t.idx,
            voice: persona === "party" ? "opposing_party" : persona,
            gender: t.gender || genderFor(persona, session?.scenario.ai_gender),
            gavel: (persona === "judge" && isOrder(t.text)) || (inHearing && persona === "reader" && t.idx === 0),
          };
        }),
    [speaker, session]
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

  const userSeat = (who) => (hotseat && who === "b" ? "opposing" : "userCounsel");
  const userLabel = (who) => (hotseat ? `Lawyer ${who.toUpperCase()}` : "You");

  const turn = useMutation({
    mutationFn: ({ text, who }) => simulatorApi.sendTurn(id, text, hotseat ? who : undefined),
    onMutate: ({ text, who }) => {
      setProblem(null);
      cancelQueue();                                            // stop any queue; this line is now the speaker
      setStage({ seat: userSeat(who), label: userLabel(who), text });
    },
    onSuccess: (data) => {
      // One bubble per speaker: the server splits a reply that has two speakers.
      const replies = data.ai_turns || [data.ai_turn];
      append({ user_turns: data.user_turns, seconds_remaining: data.seconds_remaining }, data.user_turn, ...replies);
      if (data.seconds_remaining != null) setSecondsLeft(data.seconds_remaining);
      announce(linesFor(replies));
    },
    onError: (e, { text, who }) => {
      const err = apiError(e, "Your answer could not be sent.");
      setStage(null);
      setDrafts((d) => ({ ...d, [who]: d[who] || text }));      // nothing is lost: it goes back in the box
      if (err.code === "time_limit_reached") {
        setSecondsLeft(0);
        return;
      }
      setProblem({
        message: err.status === 0 ? "The server could not be reached." : err.message,
        hint: err.status === 0 ? "Check your connection, then send again." : err.hint,
      });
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

  const advance = useMutation({
    mutationFn: ({ stage: to, witnessId }) => simulatorApi.advance(id, to, witnessId),
    onMutate: () => {
      setProblem(null);
      cancelQueue();
      stopSpeaking();
      setSpeaking(false);
    },
    onSuccess: (data) => {
      qc.setQueryData(key, (old) =>
        old ? { ...old, turns: [...old.turns, ...data.turns], hearing: { ...old.hearing, stage: data.stage, witness_id: data.witness_id } } : old);
      announce(linesFor(data.turns));
    },
    onError: (e) => {
      const err = apiError(e, "The hearing could not move on.");
      setProblem({ message: err.status === 0 ? "The server could not be reached." : err.message, hint: err.hint });
    },
  });

  const setLang = useMutation({
    mutationFn: (value) => simulatorApi.setLanguage(id, value),
    onSuccess: (data) => {
      stopSpeaking();
      setSpeaking(false);
      qc.setQueryData(key, (old) => (old ? { ...old, language: data.language } : old));
    },
    onError: (e) => toast.error(apiError(e, "Could not change the language.").message),
  });

  const waiting = turn.isPending || hint.isPending || advance.isPending;
  const timeUp = secondsLeft === 0;
  const finished = session?.status !== "active";

  const submit = useCallback(
    (who) => {
      const t = (drafts[who] ?? "").trim();
      if (!t || turn.isPending || end.isPending || secondsLeft === 0) return;
      stopSpeaking();
      setSpeaking(false);
      setDrafts((d) => ({ ...d, [who]: "" }));
      setHeard((h) => ({ ...h, [who]: false }));
      turn.mutate({ text: t, who });
    },
    [drafts, turn, end.isPending, secondsLeft]
  );

  // ---- voice input: hold to talk, let go, then check the words and press Send
  const dictated = (who) => (text, info) => {
    setCorrections(info?.changes || []);
    setDrafts((d) => ({ ...d, [who]: d[who].trim() ? `${d[who].trim()} ${text}` : text }));
    setHeard((h) => ({ ...h, [who]: true }));
    boxRefs.current[who]?.focus();
  };
  const speechA = useSpeechInput({ path: speechPath, language, onResult: dictated("a") });
  const speechB = useSpeechInput({ path: speechPath, language, onResult: dictated("b") });
  const choosePath = (value) => {
    speechA.stop();
    speechB.stop();
    setSpeechPath(value);
    writeSpeechPath(value);
    setCorrections([]);
  };
  const speechOf = { a: speechA, b: speechB };
  const beginTalk = (who) => {
    stopSpeaking();
    setSpeaking(false);
    cancelQueue();
    speechOf[who].start();
  };
  const endTalk = (who) => speechOf[who].stop();

  const objection = (who) => {
    const text = OBJECTION[language];
    setDrafts((d) => ({ ...d, [who]: d[who].startsWith(text) ? d[who] : `${text}${d[who]}` }));
    cancelQueue();
    setStage({ seat: userSeat(who), label: userLabel(who), text: language === "ur" ? "اعتراض!" : "Objection!" });
    stageTimer.current = setTimeout(() => setStage(null), 1400);
    boxRefs.current[who]?.focus();
  };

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
    if (secondsLeft === 0 && session?.status === "active") {
      const chambers = session.scenario.mode === "client_interview";
      announce([{ seat: chambers ? null : "reader", label: chambers ? "Chambers" : "Court reader",
        text: READER_TIME_UP[language], voice: chambers ? null : "reader", gender: "f", gavel: !chambers }]);
      endSession();
    }
  }, [secondsLeft, session, endSession, announce, language]);

  // The court opens: the reader calls the court to order (one tap of the gavel), then the opening line.
  useEffect(() => {
    if (session?.hearing && session.user_turns > 0 && !begun) setBegun(true);   // resumed: skip the brief
    if (session?.hearing && begun && !openingSpoken.current && session.user_turns === 0) {
      openingSpoken.current = true;                       // the opening is scripted: the reader, the opposing counsel, the judge
      announce(linesFor(session.turns));
    } else if (session && !session.hearing && !openingSpoken.current && session.turns.length === 1) {
      openingSpoken.current = true;
      const chambers = session.scenario.mode === "client_interview";
      announce([
        chambers
          ? { seat: null, label: "Chambers", text: CHAMBERS[language], voice: null, gavel: false }
          : { seat: "reader", label: "Court reader", text: READER[language](session.scenario.title), voice: "reader", gender: "f", gavel: true },
        ...linesFor(session.turns),
      ]);
    }
  }, [session, announce, linesFor, language, begun]);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [session?.turns.length, turn.isPending]);

  useEffect(
    () => () => {
      queueToken.current += 1;
      clearTimeout(stageTimer.current);
      stopSpeaking();
    },
    []
  );

  const toggleVoice = () => {
    if (voiceOn) {
      stopSpeaking();
      setSpeaking(false);
    }
    setVoiceOn((v) => !v);
  };
  const toggleSound = () => {
    setSoundOn((v) => {
      writeFlag(FLAG.sound, !v);
      return !v;
    });
  };
  const toggleProjector = () => {
    setProjector((v) => {
      writeFlag(FLAG.projector, !v);
      return !v;
    });
  };
  const toggleFullscreen = () => {
    if (document.fullscreenElement) document.exitFullscreen?.();
    else sceneRef.current?.requestFullscreen?.().catch(() => toast.error("This browser would not go full screen."));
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
  const userTurns = session.user_turns;
  const progressPct = Math.min(100, Math.round((userTurns / session.suggested_turns) * 100));
  const urdu = language === "ur";
  const labelOf = (t) => {
    if (t.speaker === "user") return hotseat && t.participant ? `Lawyer ${t.participant.toUpperCase()}` : "You";
    return (hearingInfo && t.name) || SPEAKER_LABEL[t.persona || speaker];
  };
  const boxWitness = hearingInfo?.stage === "witnesses" ? hearingInfo.cast.witnesses.find((w) => w.id === hearingInfo.witness_id) : null;
  const aiName = hearingInfo ? (boxWitness?.name || hearingInfo.cast.judge.name) : SPEAKER_LABEL[hotseat ? "judge" : speaker];
  const exhibits = exhibitsOf(sc.case_file);
  const elapsed = Math.max(0, Math.floor((Date.now() - new Date(session.started_at).getTime()) / 1000));
  const clockInfo = session.time_limit_seconds != null
    ? { label: "Time left", value: clock(secondsLeft ?? session.seconds_remaining), warn: secondsLeft != null && secondsLeft <= 60 }
    : { label: "Elapsed", value: clock(tick >= 0 ? elapsed : 0), warn: false };
  const listening = speechA.listening ? "a" : speechB.listening ? "b" : null;
  const shownStage = listening
    ? { seat: userSeat(listening), label: userLabel(listening), text: speechOf[listening].interim || "Listening…" }
    : stage;
  const thinkingSeat = hearingInfo
    ? (turn.isPending ? (boxWitness ? "witness" : "judge") : advance.isPending ? "judge" : null)
    : turn.isPending ? seatForPersona(hotseat ? "judge" : speaker) : null;
  const canObject = (sc.mode === "oral_argument" || sc.mode === "hearing") && hearingInfo?.stage !== "order";
  const orderGiven = hearingInfo?.stage === "order";
  const idleText = sc.mode === "client_interview" ? "Interview in chambers. Ask your first question."
    : hotseat ? "Both counsel are before the court. Lawyer A or Lawyer B may speak." : "The court is in session.";
  const panels = hotseat
    ? session.participants.map((p) => ({ who: p.id, title: p.label, sub: p.role }))
    : [{ who: "a", title: "Your answer", sub: "" }];

  if (hearingInfo && !begun && userTurns === 0 && !finished) {
    return (
      <AppShell title="Prepare for hearing">
        <CaseBrief
          session={session}
          language={language}
          onBegin={() => {
            setHeld(new Set(session.turns.map((t) => t.idx)));
            setBegun(true);
          }}
          onLanguage={(l) => l !== language && setLang.mutate(l)}
          pending={setLang.isPending}
        />
      </AppShell>
    );
  }

  const visible = session.turns.filter((t) => !held.has(t.idx));
  const brief = hearingInfo?.brief;
  const tabs = [
    {
      id: "brief", label: "Case brief",
      content: brief ? (
        <div className="space-y-3">
          <p className="ds-meta">{brief.client.name}, {brief.client.label.toLowerCase()}. What my client told me:</p>
          <ul className="space-y-2 list-disc pl-5" data-testid="brief-account">{brief.account.map((f) => <li key={f}>{f}</li>)}</ul>
          <p className="ds-meta">The other side, as pleaded:</p>
          <p>{brief.their_claim}</p>
        </div>
      ) : (
        <ul className="space-y-2 list-disc pl-5">{sc.case_file.facts.map((f) => <li key={f}>{f}</li>)}</ul>
      ),
    },
    {
      id: "exhibits", label: `Exhibits${exhibits.length ? ` (${exhibits.length})` : ""}`,
      content: exhibits.length ? (
        <ul className="space-y-2" data-testid="exhibits">
          {exhibits.map((x) => (
            <li key={x.letter + x.text} className="flex items-start gap-3">
              <span className="mt-0.5 inline-flex h-6 min-w-[26px] items-center justify-center rounded-ds-sm bg-ds-ink px-1.5 text-[12px] font-semibold text-white">{x.letter}</span>
              <span className="flex items-start gap-1.5"><FileText className="h-4 w-4 mt-1 shrink-0 text-ds-text-2" aria-hidden="true" />{x.text}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="ds-meta">No exhibits yet. The client has not shown you any papers: ask what she has.</p>
      ),
    },
    {
      id: "goals", label: "Goals",
      content: (
        <ul className="space-y-2 list-disc pl-5">{(brief ? brief.goals : sc.learning_goals).map((g) => <li key={g}>{g}</li>)}</ul>
      ),
    },
  ];
  const sideFooter = (
    <div className="space-y-2">
      <p className="ds-meta" data-testid="answers-count">
        {userTurns} {userTurns === 1 ? "answer" : "answers"} · aim for {session.suggested_turns} or more
      </p>
      <div className="h-1.5 rounded-full bg-ds-rule" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progressPct} aria-label="Answers given">
        <div className="h-1.5 rounded-full bg-ds-ink" style={{ width: `${progressPct}%` }} />
      </div>
      {isStudent && !hotseat && (
        <button onClick={() => hint.mutate()} disabled={waiting || finished || session.hints_used >= session.hint_limit}
          className="ds-btn-secondary w-full !min-h-[36px]" data-testid="coach-hint" title="A hint points to a technique. It never gives the answer. Hints are in English.">
          <Lightbulb className="h-4 w-4" aria-hidden="true" />
          Coach hint ({Math.max(0, session.hint_limit - session.hints_used)} left)
        </button>
      )}
    </div>
  );
  const notices = [
    problem && { tone: "seal", key: "problem", text: `${problem.message} ${problem.hint || ""}` },
    corrections.length > 0 && {
      tone: "sheet", key: "corr", testid: "corrections",
      text: `Legal glossary corrected: ${corrections.map((c) => `${c.from} → ${c.to}`).join("، ")}. Check the words before sending.`,
    },
    !speechA.supported && {
      tone: "review", key: "nomic",
      text: speechPath === "whisper"
        ? "Recording is not available here, or the microphone is blocked. Use Settings to switch to Browser mic, or type."
        : "Voice input is not available in this browser. Use Chrome or Edge, or Settings > Server (Whisper). You can type.",
    },
    (speechA.error || speechB.error) && { tone: "review", key: "speecherr", text: speechA.error || speechB.error, dismiss: true },
    ttsNotice && { tone: "review", key: "tts", text: ttsNotice, testid: "tts-notice" },
    timeUp && { tone: "seal", key: "time", text: "Time is up. Ending the session to prepare your feedback…" },
  ].filter(Boolean);
  const TONE = { seal: "bg-ds-seal-tint text-ds-seal", review: "bg-ds-review-tint text-ds-review", sheet: "bg-ds-sheet text-ds-text" };

  return (
    <AppShell bare>
      <div className={`flex-1 min-h-0 overflow-y-auto ${projector ? "court-projector" : ""}`}>
        <div className="mx-auto w-full max-w-[1760px] px-3 sm:px-5 py-3 space-y-3">
          {/* ---------------------------------------------------------- slim header */}
          <header className="flex flex-nowrap items-center justify-between gap-x-4">
            <div className="min-w-0 flex items-center gap-3">
              <h1 className="ds-h4 truncate" title={`${sc.title}. You: ${sc.user_role}. The AI: ${sc.ai_role}.`}>{sc.title}</h1>
              <span className="ds-tag-review shrink-0" data-testid="mock-tag" title={`${sc.review_status}. The AI plays from a file of invented facts and does not look up the law yet.`}>Mock data</span>
              <span className="ds-meta hidden xl:inline truncate">
                {hearingInfo ? `Acting for ${hearingInfo.cast.my_client.name}` : `You: ${sc.user_role}`} · {hotseat ? "Two lawyers" : isStudent ? "Student mode" : "Lawyer mode"}
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden" role="group" aria-label="Conversation language">
                {["en", "ur"].map((l) => (
                  <button
                    key={l}
                    type="button"
                    onClick={() => l !== language && setLang.mutate(l)}
                    disabled={setLang.isPending || finished}
                    aria-pressed={language === l}
                    className={`min-h-[36px] px-3 font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-ds-ink ${
                      language === l ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"
                    } ${l === "ur" ? "ds-urdu-input" : ""}`}
                  >
                    {LANGUAGE_LABEL[l]}
                  </button>
                ))}
              </div>
              <SettingsMenu
                soundOn={soundOn} onSound={toggleSound}
                voiceOn={voiceOn} voiceAvailable={support.synthesis} onVoice={toggleVoice}
                speechPath={speechPath} onSpeechPath={choosePath}
                projector={projector} onProjector={toggleProjector}
              />
              <button onClick={endSession} disabled={end.isPending || finished} className="ds-btn-secondary !min-h-[36px] !px-3">
                {end.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                End and get feedback
              </button>
            </div>
          </header>

          <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_300px] xl:grid-cols-[minmax(0,1fr)_360px]">
            <div className="min-w-0 space-y-3">
              {/* -------------------------------------------------------- the courtroom */}
              <div className="mx-auto w-full" style={{ maxWidth: "min(100%, calc((100vh - 500px) * 2.7))" }}>
                <CourtroomScene
                  rootRef={sceneRef}
                  scenario={sc}
                  hotseat={hotseat}
                  participants={session.participants}
                  hearing={hearingInfo}
                  stage={shownStage}
                  thinkingSeat={thinkingSeat}
                  gavelKey={gavelKey}
                  clock={clockInfo}
                  fullscreen={fullscreen}
                  onFullscreen={toggleFullscreen}
                  idleText={idleText}
                />
              </div>

              {hearingInfo && (
                <StageBar
                  hearing={hearingInfo}
                  pending={advance.isPending}
                  disabled={waiting || finished || timeUp}
                  onAdvance={(to, witnessId) => advance.mutate({ stage: to, witnessId })}
                  onEnd={endSession}
                  ending={end.isPending}
                />
              )}

              {/* -------------------------------------------------------- the conversation */}
              <section aria-label="The hearing" className="min-w-0">
                <div
                  ref={listRef}
                  className="h-[clamp(96px,15vh,230px)] overflow-y-auto border border-ds-rule rounded-ds bg-ds-sheet p-3 space-y-2"
                  aria-live="polite"
                  aria-label="Transcript"
                  data-testid="transcript"
                >
                  {visible.map((t) => (
                    <TurnBubble key={t.idx} turn={t} label={labelOf(t)} hotseat={hotseat} />
                  ))}
                  {(waiting || (stage?.preparing && !waiting)) && (
                    <p className="flex items-center gap-2 ds-meta" role="status" data-testid="thinking">
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                      {hint.isPending ? "The coach is thinking…" : waiting ? `${aiName} is thinking…` : `${stage.label} is speaking…`}
                    </p>
                  )}
                </div>

                {notices.length > 0 && (
                  <div className="mt-2 space-y-1.5">
                    {notices.map((n) => (
                      <p key={n.key} role={n.tone === "seal" ? "alert" : "status"} data-testid={n.testid}
                        className={`flex items-start justify-between gap-3 rounded-ds px-3 py-1.5 text-[14px] leading-5 ${TONE[n.tone]}`}>
                        <span>{n.text}</span>
                        {n.dismiss && <button onClick={() => { speechA.clearError(); speechB.clearError(); }} className="ds-link shrink-0">Dismiss</button>}
                      </p>
                    ))}
                  </div>
                )}

                {/* ---------------------------------------------------- talk or type, one panel per lawyer */}
                <div className={`mt-3 grid gap-3 ${hotseat ? "md:grid-cols-2" : ""}`}>
                  {panels.map((p) => (
                    <LawyerPanel
                      key={p.who}
                      panel={p}
                      hotseat={hotseat}
                      urdu={urdu}
                      speech={speechOf[p.who]}
                      otherListening={listening !== null && listening !== p.who}
                      draft={drafts[p.who]}
                      heard={heard[p.who]}
                      onDraft={(v) => setDrafts((d) => ({ ...d, [p.who]: v }))}
                      boxRef={(el) => { boxRefs.current[p.who] = el; }}
                      busy={waiting || finished || timeUp || orderGiven}
                      sending={turn.isPending}
                      speaking={speaking}
                      speakerName={stage?.label || aiName}
                      canObject={canObject}
                      onBegin={() => beginTalk(p.who)}
                      onEnd={() => endTalk(p.who)}
                      onSend={() => submit(p.who)}
                      onObjection={() => objection(p.who)}
                    />
                  ))}
                </div>
              </section>
            </div>

            {/* -------------------------------------------------------- right: tabs */}
            <aside aria-label="The case" className="min-w-0 lg:sticky lg:top-3 lg:self-start">
              <SideTabs tabs={tabs} footer={sideFooter} />
            </aside>
          </div>
        </div>
      </div>
    </AppShell>
  );
}

// One lawyer's controls, in one compact row: the push-to-talk button, the editable box, Objection and Send.
function LawyerPanel({
  panel, hotseat, urdu, speech, otherListening, draft, heard, onDraft, boxRef, busy, sending, speaking, speakerName,
  canObject, onBegin, onEnd, onSend, onObjection,
}) {
  const micOff = !speech.supported || busy || otherListening || speech.busy;
  const status = !speech.supported
    ? "Microphone not available"
    : speech.busy
      ? "Transcribing on the server…"
      : speech.listening
        ? "Listening… let go when you finish"
        : speaking
          ? `${speakerName} is speaking. Hold to interrupt.`
          : otherListening ? "The other lawyer is speaking" : `Hold to talk (${urdu ? "Urdu" : "English"}) or hold Space`;
  return (
    <div className={hotseat ? "rounded-ds border border-ds-rule p-3 bg-ds-sheet/60" : ""} data-panel={panel.who}>
      {hotseat && (
        <p className="ds-h4 mb-1">
          {panel.title} <span className="ds-meta font-normal">{panel.sub}</span>
        </p>
      )}
      <div className="flex items-start gap-3">
        <div className="flex w-[104px] shrink-0 flex-col items-center gap-1">
          <button
            type="button"
            disabled={micOff}
            onPointerDown={(e) => {
              e.preventDefault();
              e.currentTarget.setPointerCapture?.(e.pointerId);
              onBegin();
            }}
            onPointerUp={onEnd}
            onPointerCancel={onEnd}
            onKeyDown={(e) => {
              if ((e.key === " " || e.key === "Enter") && !e.repeat) {
                e.preventDefault();
                onBegin();
              }
            }}
            onKeyUp={(e) => {
              if (e.key === " " || e.key === "Enter") {
                e.preventDefault();
                onEnd();
              }
            }}
            aria-pressed={speech.listening}
            aria-label={`Hold to talk${hotseat ? ` as ${panel.title}` : ""} in ${urdu ? "Urdu" : "English"}`}
            className={`relative h-16 w-16 rounded-full flex items-center justify-center text-white select-none touch-none
              transition-colors focus-visible:outline focus-visible:outline-4 focus-visible:outline-offset-2 focus-visible:outline-ds-ink
              disabled:bg-ds-disabled disabled:text-ds-text-2 disabled:cursor-not-allowed ${
              speech.listening ? "bg-ds-seal" : "bg-ds-ink hover:bg-ds-ink-2"
            }`}
          >
            {speech.listening && <span className="absolute inset-0 rounded-full border-4 border-ds-seal/40 animate-ping" aria-hidden="true" />}
            {speech.busy ? <Loader2 className="h-7 w-7 animate-spin" aria-hidden="true" /> : speech.supported ? <Mic className="h-7 w-7" strokeWidth={1.6} aria-hidden="true" /> : <MicOff className="h-7 w-7" strokeWidth={1.6} aria-hidden="true" />}
          </button>
          <p className="text-center text-[12px] leading-4 text-ds-text-2" role="status">{status}</p>
        </div>

        <form
          className="min-w-0 flex-1"
          onSubmit={(e) => {
            e.preventDefault();
            onSend();
          }}
        >
          {speech.listening && (
            <div className="mb-1 flex items-center justify-between gap-3">
              <p className="ds-body min-w-0 truncate" dir={urdu ? "rtl" : "ltr"} lang={urdu ? "ur" : "en"} data-testid="interim">
                {speech.interim || "…"}
              </p>
              <button type="button" onClick={onEnd} className="ds-btn-secondary !min-h-[32px] !px-3 shrink-0">Done speaking</button>
            </div>
          )}
          <label htmlFor={`typed-answer-${panel.who}`} className="sr-only">
            {heard ? "What I heard: check it, edit it if needed, then press Send" : "Your answer: type, or use the microphone and check the words here"}
          </label>
          <div className="flex items-stretch gap-2">
            <textarea
            id={`typed-answer-${panel.who}`}
            ref={boxRef}
            value={draft}
            onChange={(e) => onDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                onSend();
              }
            }}
            rows={2}
            maxLength={1500}
            dir={urdu || isUrdu(draft) ? "rtl" : "ltr"}
            lang={urdu ? "ur" : "en"}
            placeholder={heard ? "What I heard: check it, edit it, then press Send" : urdu ? "اپنا جواب یہاں لکھیں" : hotseat ? `${panel.title}: type, or use the microphone` : "Your answer: type or use the microphone. Enter sends."}
            disabled={busy}
            className={`ds-input py-2 min-h-[76px] flex-1 resize-none ${urdu || isUrdu(draft) ? "ds-urdu-input" : ""} ${heard ? "border-ds-seal" : ""}`}
          />
            <div className="flex w-[104px] shrink-0 flex-col gap-2">
              <button
                type="button"
                onClick={onObjection}
                disabled={busy || !canObject}
                title={canObject ? "Object to what was just said, then give the ground" : "Objections are made before a judge: use a hearing scenario"}
                className="ds-btn-secondary !min-h-[34px] !px-2"
              >
                <GavelIcon className="h-4 w-4" aria-hidden="true" /> Objection
              </button>
              <button type="submit" disabled={!draft.trim() || busy} className="ds-btn-primary !min-h-[34px] !px-2">
                {sending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                Send{hotseat ? ` ${panel.who.toUpperCase()}` : ""}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}

function TurnBubble({ turn, label, hotseat }) {
  const rtl = isUrdu(turn.text);
  if (turn.speaker === "coach") {
    return (
      <div className="mx-auto max-w-[90%] p-3 rounded-ds bg-ds-review-tint text-ds-review ds-body">
        <p className="ds-eyebrow text-ds-review">Coach hint</p>
        <p>{turn.text}</p>
      </div>
    );
  }
  const mine = turn.speaker === "user";
  const b = turn.participant === "b";
  return (
    // one lawyer: you on the right, the AI on the left; two lawyers: A on the left, B on the right, the judge in the middle
    <div className={`flex ${mine ? (hotseat && !b ? "justify-start" : "justify-end") : hotseat ? "justify-center" : "justify-start"}`}>
      <div
        className={`max-w-[88%] px-4 py-2.5 rounded-ds ${
          mine ? (b ? "bg-ds-seal text-white" : "bg-ds-ink text-white") : "bg-ds-paper border border-ds-rule text-ds-text"
        }`}
        data-speaker={turn.speaker === "ai" ? turn.persona : turn.participant || "user"}
      >
        <p className={`ds-eyebrow ${mine ? "text-white/70" : ""}`}>{label}</p>
        <p
          className={`ds-body whitespace-pre-wrap ${rtl ? "ds-urdu" : ""}`}
          style={mine ? { color: "inherit" } : undefined}
          {...dirProps(turn.text)}
        >
          <Mixed text={turn.text} />
        </p>
      </div>
    </div>
  );
}
