// Practice Simulator session page: the live courtroom or client interview, with voice or typed turns, objections, hints, stages and a timer.
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  AlertCircle, FileText, Gavel as GavelIcon, Lightbulb, Loader2, MonitorUp, Mic, MicOff, TriangleAlert, Volume2,
  VolumeX, Bell, BellOff,
} from "lucide-react";
import AppShell from "@/components/layout/AppShell";
import { ROUTES } from "@/constants";
import { simulatorApi, apiError } from "./api";
import { LANGUAGE_LABEL, SPEAKER_LABEL, clock, isUrdu } from "./meta";
import { playLine } from "./voiceplayer";
import {
  hasVoiceFor, onVoicesChanged, readSpeechPath, speak, stopSpeaking, useSpeechInput, voiceSupport, writeSpeechPath,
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
  // Re-render once a second so the elapsed-time clock updates.
  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    const on = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", on);
    return () => document.removeEventListener("fullscreenchange", on);
  }, []);

  // ---- who speaks: a queue of lines, each lit on its seat, shown as a subtitle, spoken in its own voice
  const announce = useCallback(
    (items) => {
      queueToken.current += 1;
      const token = queueToken.current;
      clearTimeout(stageTimer.current);
      const step = (n) => {
        if (token !== queueToken.current) return;
        if (n >= items.length) {
          setSpeaking(false);
          stageTimer.current = setTimeout(() => token === queueToken.current && setStage(null), 1600);
          return;
        }
        const it = items[n];
        setStage({ seat: it.seat, label: it.label, text: it.text });
        if (it.gavel && soundOn && playGavel()) setGavelKey((k) => k + 1);
        let moved = false;
        const next = () => {
          if (moved) return;
          moved = true;
          clearTimeout(stageTimer.current);
          step(n + 1);
        };
        const dwell = Math.max(1800, 45 * it.text.length);
        if (!(voiceOn && it.voice)) {
          setSpeaking(false);
          stageTimer.current = setTimeout(next, dwell);
          return;
        }
        // The server voice first: the seat stays lit for the length of the audio. The browser voice is a fallback only.
        setSpeaking(false);
        stageTimer.current = setTimeout(() => !moved && setSpeaking(false), 0);
        playLine(
          { text: it.text, language, role: it.voice, gender: it.gender || "m" },
          { onStart: () => token === queueToken.current && setSpeaking(true) }
        ).then((res) => {
          if (token !== queueToken.current || moved) return;
          if (res.ok) {
            setTtsNotice("");
            setSpeaking(false);
            if (res.reason === "ended") next();
            return;
          }
          const why = res.reason === "blocked"
            ? "The browser blocked sound until you click on the page. Press Begin or any button, then continue."
            : "The server voice could not be reached.";
          const spoke = support.synthesis && speak(it.text, it.voice, { language, onEnd: next });
          setTtsNotice(spoke ? `${why} Using the browser's own voice instead.` : `${why} Read the text on screen.`);
          setSpeaking(Boolean(spoke));
          stageTimer.current = setTimeout(next, spoke ? 20000 : dwell);
        });
      };
      step(0);
    },
    [soundOn, voiceOn, support.synthesis, language]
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
      queueToken.current += 1;                                  // stop any queue; this line is now the speaker
      clearTimeout(stageTimer.current);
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
      queueToken.current += 1;
      clearTimeout(stageTimer.current);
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
    queueToken.current += 1;
    speechOf[who].start();
  };
  const endTalk = (who) => speechOf[who].stop();

  const objection = (who) => {
    const text = OBJECTION[language];
    setDrafts((d) => ({ ...d, [who]: d[who].startsWith(text) ? d[who] : `${text}${d[who]}` }));
    queueToken.current += 1;
    clearTimeout(stageTimer.current);
    setStage({ seat: userSeat(who), label: userLabel(who), text: language === "ur" ? "اعتراض!" : "Objection!" });
    stageTimer.current = setTimeout(() => setStage(null), 1400);
    boxRefs.current[who]?.focus();
  };

  // ---- effects
  // Seed the countdown once from the server's remaining time; after that it counts down locally.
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

  // On unmount only: cancel the speech queue, its stage timer and any voice still speaking.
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
  const urduVoiceMissing = urdu && support.synthesis && voiceOn && !hasVoiceFor("ur");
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
          onBegin={() => setBegun(true)}
          onLanguage={(l) => l !== language && setLang.mutate(l)}
          pending={setLang.isPending}
        />
      </AppShell>
    );
  }

  return (
    <AppShell bare>
      <div className={`flex-1 min-h-0 overflow-y-auto ${projector ? "court-projector" : ""}`}>
        <div className="mx-auto w-full max-w-[1480px] px-4 sm:px-6 lg:px-10 py-6 space-y-6">
          {/* ---------------------------------------------------------- header */}
          <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
            <div className="min-w-0 flex-1 basis-[340px]">
              <p className="ds-meta">
                {sc.mode_label} · {hotseat ? "Two lawyers, one laptop" : isStudent ? "Student mode" : "Lawyer mode"}
              </p>
              <h1 className="ds-h2 !text-[28px] !leading-[34px]">{sc.title}</h1>
              <p className="ds-meta mt-1">
                {hotseat ? `${session.participants[0].label}: ${session.participants[0].role}. ${session.participants[1].label}: ${session.participants[1].role}.`
                  : `You: ${sc.user_role}. The AI: ${sc.ai_role}.`}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden" role="group" aria-label="Conversation language">
                {["en", "ur"].map((l) => (
                  <button
                    key={l}
                    type="button"
                    onClick={() => l !== language && setLang.mutate(l)}
                    disabled={setLang.isPending || finished}
                    aria-pressed={language === l}
                    className={`min-h-[40px] px-4 font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-ds-ink ${
                      language === l ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"
                    } ${l === "ur" ? "ds-urdu-input" : ""}`}
                  >
                    {LANGUAGE_LABEL[l]}
                  </button>
                ))}
              </div>
              <div className="inline-flex rounded-ds border border-ds-ink overflow-hidden" role="group" aria-label="Speech input" data-testid="speech-path">
                {[["chrome", "Browser mic"], ["whisper", "Server (Whisper)"]].map(([v, l]) => (
                  <button key={v} type="button" onClick={() => choosePath(v)} aria-pressed={speechPath === v}
                    title={v === "chrome" ? "Chrome's own recognition (ur-PK / en-US)" : "Record, then Whisper large-v3 on the server"}
                    className={`min-h-[40px] px-3 font-semibold ${speechPath === v ? "bg-ds-ink-2 text-white" : "bg-transparent text-ds-text hover:bg-ds-sheet"}`}>
                    {l}
                  </button>
                ))}
              </div>
              {support.synthesis && (
                <button onClick={toggleVoice} className="ds-btn-secondary !min-h-[40px] !px-4" aria-pressed={voiceOn}>
                  {voiceOn ? <Volume2 className="h-4 w-4" aria-hidden="true" /> : <VolumeX className="h-4 w-4" aria-hidden="true" />}
                  Voice {voiceOn ? "on" : "off"}
                </button>
              )}
              <button onClick={toggleSound} className="ds-btn-secondary !min-h-[40px] !px-4" aria-pressed={soundOn}>
                {soundOn ? <Bell className="h-4 w-4" aria-hidden="true" /> : <BellOff className="h-4 w-4" aria-hidden="true" />}
                Gavel {soundOn ? "on" : "off"}
              </button>
              <button onClick={toggleProjector} className="ds-btn-secondary !min-h-[40px] !px-4" aria-pressed={projector}>
                <MonitorUp className="h-4 w-4" aria-hidden="true" /> Projector view
              </button>
              <button onClick={endSession} disabled={end.isPending || finished} className="ds-btn-secondary !min-h-[40px] !px-4">
                {end.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
                End and get feedback
              </button>
            </div>
          </header>

          {/* ---------------------------------------------------------- the courtroom */}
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

          <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_320px]">
            {/* -------------------------------------------------------- transcript and controls */}
            <section aria-label="The hearing" className="min-w-0">
              <div
                ref={listRef}
                className="h-[28vh] min-h-[190px] overflow-y-auto border border-ds-rule rounded-ds bg-ds-sheet p-4 sm:p-5 space-y-3"
                aria-live="polite"
                aria-label="Transcript"
              >
                {session.turns.map((t) => (
                  <TurnBubble key={t.idx} turn={t} label={labelOf(t)} hotseat={hotseat} />
                ))}
                {waiting && (
                  <p className="flex items-center gap-2 ds-meta" role="status">
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    {hint.isPending ? "The coach is thinking…" : `${aiName} is thinking…`}
                  </p>
                )}
              </div>

              {problem && (
                <div className="mt-4 p-4 rounded-ds bg-ds-seal-tint text-ds-seal ds-body" role="alert">
                  <p className="font-semibold">{problem.message}</p>
                  {problem.hint && <p>{problem.hint}</p>}
                </div>
              )}
              {corrections.length > 0 && (
                <p className="mt-4 p-4 rounded-ds bg-ds-sheet ds-body" role="status" data-testid="corrections">
                  <strong>Legal glossary corrected:</strong>{" "}
                  {corrections.map((c) => `${c.from} → ${c.to}`).join("، ")}. Check the words in the box before sending.
                </p>
              )}
              {!speechA.supported && (
                <p className="mt-4 flex items-start gap-3 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="status">
                  <MicOff className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
                  <span>
                    {speechPath === "whisper"
                      ? "Recording is not available in this browser or the microphone is blocked. Switch to Browser mic, or type your answers below."
                      : "Voice input is not available in this browser. Use Chrome or Edge, or switch to Server (Whisper). You can type your answers below."}
                  </span>
                </p>
              )}
              {(speechA.error || speechB.error) && (
                <p className="mt-4 flex items-start justify-between gap-3 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="alert">
                  <span>{speechA.error || speechB.error}</span>
                  <button onClick={() => { speechA.clearError(); speechB.clearError(); }} className="ds-link shrink-0">Dismiss</button>
                </p>
              )}
              {ttsNotice && (
                <p className="mt-4 flex items-start gap-3 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="status">
                  <VolumeX className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
                  <span>{ttsNotice}</span>
                </p>
              )}
              {urduVoiceMissing && ttsNotice && (
                <p className="mt-4 flex items-start gap-3 p-4 rounded-ds bg-ds-review-tint text-ds-review ds-body" role="status">
                  <VolumeX className="h-5 w-5 mt-0.5 shrink-0" aria-hidden="true" />
                  <span>
                    No Urdu voice is installed in this browser, so the Urdu replies are shown as text only and are
                    not spoken. You can add an Urdu voice in your system&apos;s speech settings.
                  </span>
                </p>
              )}
              {timeUp && (
                <p className="mt-4 p-4 rounded-ds bg-ds-seal-tint text-ds-seal ds-body font-semibold" role="alert">
                  Time is up. Ending the session to prepare your feedback…
                </p>
              )}

              {/* ------------------------------------------------------ talk or type, one panel per lawyer */}
              <div className={`mt-6 grid gap-6 ${hotseat ? "md:grid-cols-2" : ""}`}>
                {panels.map((p) => (
                  <LawyerPanel
                    key={p.who}
                    panel={p}
                    hotseat={hotseat}
                    urdu={urdu}
                    support={support}
                    speech={speechOf[p.who]}
                    otherListening={listening !== null && listening !== p.who}
                    draft={drafts[p.who]}
                    heard={heard[p.who]}
                    onDraft={(v) => setDrafts((d) => ({ ...d, [p.who]: v }))}
                    boxRef={(el) => { boxRefs.current[p.who] = el; }}
                    busy={waiting || finished || timeUp || orderGiven}
                    sending={turn.isPending}
                    speaking={speaking}
                    aiName={aiName}
                    canObject={canObject}
                    onBegin={() => beginTalk(p.who)}
                    onEnd={() => endTalk(p.who)}
                    onSend={() => submit(p.who)}
                    onObjection={() => objection(p.who)}
                  />
                ))}
              </div>
            </section>

            {/* -------------------------------------------------------- side panel */}
            <aside aria-label="The case" className="space-y-7">
              <div className="ds-section">
                <p className="ds-eyebrow mb-2">Progress</p>
                <p className="ds-body">
                  {userTurns} {userTurns === 1 ? "answer" : "answers"} · aim for {session.suggested_turns} or more
                </p>
                <div className="mt-2 h-2 rounded-full bg-ds-rule" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progressPct} aria-label="Answers given">
                  <div className="h-2 rounded-full bg-ds-ink" style={{ width: `${progressPct}%` }} />
                </div>
              </div>

              <div className="ds-section" aria-label="Exhibits">
                <p className="ds-eyebrow mb-2">Exhibits</p>
                {exhibits.length ? (
                  <ul className="space-y-2" data-testid="exhibits">
                    {exhibits.map((x) => (
                      <li key={x.letter + x.text} className="flex items-start gap-3 ds-body">
                        <span className="mt-0.5 inline-flex h-6 min-w-[26px] items-center justify-center rounded-ds-sm bg-ds-ink px-1.5 text-[12px] font-semibold text-white">{x.letter}</span>
                        <span className="flex items-start gap-1.5"><FileText className="h-4 w-4 mt-1 shrink-0 text-ds-text-2" aria-hidden="true" />{x.text}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="ds-meta">No exhibits yet. The client has not shown you any papers: ask what she has.</p>
                )}
              </div>

              {isStudent && !hotseat && (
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
                  <p className="ds-meta mt-2">A hint points to a technique. It never gives the answer. Hints are in English.</p>
                </div>
              )}

              <div className="ds-section">
                <p className="ds-eyebrow mb-2">The case</p>
                <ul className="space-y-2 ds-body list-disc pl-5">
                  {sc.case_file.facts.map((f) => (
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
                <span>{sc.review_status}. The AI plays from a file of invented facts and does not look up the law yet.{sc.mode !== "client_interview" && " The court reader is a scripted announcer, not the AI."}</span>
              </p>
            </aside>
          </div>
        </div>
      </div>
    </AppShell>
  );
}

// One lawyer's controls: the big push-to-talk button, the editable box and Send.
function LawyerPanel({
  panel, hotseat, urdu, support, speech, otherListening, draft, heard, onDraft, boxRef, busy, sending, speaking, aiName,
  canObject, onBegin, onEnd, onSend, onObjection,
}) {
  const micOff = !speech.supported || busy || otherListening || speech.busy;
  return (
    <div className={hotseat ? "rounded-ds border border-ds-rule p-4 bg-ds-sheet/60" : ""} data-panel={panel.who}>
      {hotseat && (
        <p className="ds-h4 mb-1">
          {panel.title} <span className="ds-meta font-normal">{panel.sub}</span>
        </p>
      )}
      <div className="flex flex-col items-center gap-2">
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
          className={`relative ${hotseat ? "h-20 w-20" : "h-24 w-24"} rounded-full flex items-center justify-center text-white select-none touch-none
            transition-colors focus-visible:outline focus-visible:outline-4 focus-visible:outline-offset-4 focus-visible:outline-ds-ink
            disabled:bg-ds-disabled disabled:text-ds-text-2 disabled:cursor-not-allowed ${
            speech.listening ? "bg-ds-seal" : "bg-ds-ink hover:bg-ds-ink-2"
          }`}
        >
          {speech.listening && <span className="absolute inset-0 rounded-full border-4 border-ds-seal/40 animate-ping" aria-hidden="true" />}
          {speech.busy ? <Loader2 className="h-10 w-10 animate-spin" aria-hidden="true" /> : speech.supported ? <Mic className="h-10 w-10" strokeWidth={1.6} aria-hidden="true" /> : <MicOff className="h-10 w-10" strokeWidth={1.6} aria-hidden="true" />}
        </button>
        <p className="ds-meta text-center" role="status">
          {!speech.supported
            ? "Microphone not available"
            : speech.busy
              ? "Transcribing on the server…"
              : speech.listening
              ? "Listening… let go when you finish"
              : speaking
                ? `${aiName} is speaking. Hold to talk and interrupt.`
                : otherListening ? "The other lawyer is speaking" : `Hold to talk (${urdu ? "Urdu" : "English"}), or hold Space`}
        </p>
        {speech.listening && (
          <>
            <p className="ds-body text-center max-w-prose" dir={urdu ? "rtl" : "ltr"} lang={urdu ? "ur" : "en"} data-testid="interim">
              {speech.interim || "…"}
            </p>
            <button type="button" onClick={onEnd} className="ds-btn-secondary !min-h-[40px] !px-4">
              Done speaking
            </button>
          </>
        )}
      </div>

      <form
        className="mt-4"
        onSubmit={(e) => {
          e.preventDefault();
          onSend();
        }}
      >
        <label htmlFor={`typed-answer-${panel.who}`} className="ds-label">
          {heard ? "What I heard: check it, edit it if needed, then press Send" : hotseat ? `${panel.title}: type, or use the microphone and check the words here` : "Your answer: type, or use the microphone and check the words here"}
        </label>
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
          placeholder={urdu ? "اپنا جواب یہاں لکھیں" : "Press Enter to send. Courtroom answers are short."}
          disabled={busy}
          className={`ds-input py-3 min-h-[72px] resize-y ${urdu || isUrdu(draft) ? "ds-urdu-input" : ""} ${heard ? "border-ds-seal" : ""}`}
        />
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={onObjection}
            disabled={busy || !canObject}
            title={canObject ? "Object to what was just said, then give the ground" : "Objections are made before a judge: use a hearing scenario"}
            className="ds-btn-secondary !min-h-[44px]"
          >
            <GavelIcon className="h-5 w-5" aria-hidden="true" /> Objection
          </button>
          <button type="submit" disabled={!draft.trim() || busy} className="ds-btn-primary">
            {sending && <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />}
            Send{hotseat ? ` as ${panel.title}` : ""}
          </button>
        </div>
      </form>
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
          dir={rtl ? "rtl" : undefined}
          lang={rtl ? "ur" : undefined}
        >
          {turn.text}
        </p>
      </div>
    </div>
  );
}
