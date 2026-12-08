// Speech for the Practice Simulator: browser and server (Whisper) speech-to-text hooks, and browser text-to-speech helpers.
import { useCallback, useEffect, useRef, useState } from "react";
import { stopAudio } from "./voiceplayer";
import { simulatorApi } from "./api";

// Voice for the Practice Simulator, using the browser's Web Speech API only:
// SpeechRecognition for the microphone and speechSynthesis for the AI's voice.
// Nothing is sent to LegalEase except the text the user chooses to send.
//
// Recognition works in Chrome and Edge (they send the audio to the browser
// vendor's speech service, so it needs the internet). Firefox has no
// SpeechRecognition. Every failure falls back to typing. Whether a browser
// really recognises Urdu (ur-PK) or has an Urdu voice depends on the browser
// and the operating system: the page checks and says so; it never assumes.

export const RECOGNITION_LANG = { en: "en-US", ur: "ur-PK" };

const getRecognition = () =>
  typeof window === "undefined" ? null : window.SpeechRecognition || window.webkitSpeechRecognition || null;

export const voiceSupport = () => ({
  recognition: Boolean(getRecognition()),
  synthesis: typeof window !== "undefined" && "speechSynthesis" in window,
});

// A plain-words message for each way recognition can fail.
export const recognitionErrorMessage = (code, language = "en") => {
  const urdu = language === "ur";
  switch (code) {
    case "not-allowed":
    case "service-not-allowed":
      return "The microphone is blocked. Allow it in the browser's address bar, or type your answer instead.";
    case "audio-capture":
      return "No microphone was found. Plug one in, or type your answer instead.";
    case "no-speech":
      return "I did not hear anything. Hold the button, speak, then let go.";
    case "network":
      return "The browser's speech service could not be reached (it needs the internet). Type your answer instead.";
    case "language-not-supported":
      return urdu
        ? "This browser cannot recognise Urdu speech. Type your answer instead."
        : "This browser cannot recognise English speech. Type your answer instead.";
    default:
      return "Voice input stopped working. Type your answer instead.";
  }
};

// Timings for listening, in milliseconds.
export const LISTEN = {
  settle: 450,        // after release: wait this long for the last words, then take what we have and stop at once
  silenceAfterWords: 1500,
  silenceNoWords: 8000,
  maxListen: 30000,   // the microphone never listens longer than this
};

/**
 * Push-to-talk recognition. start() on press, stop() on release (or the "Done speaking" button).
 * Interim words are shown while talking. On release the recognition is aborted at once (after a short
 * settle time for the last words) and the words go to the editable box: no waiting for the browser's own
 * end-of-speech, which can take a minute. It also stops by itself after 1.5 s of silence following words,
 * 8 s with no words, and 30 s in all. Nothing is sent until the user presses Send.
 */
export function useSpeechRecognition({ onResult, language = "en" }) {
  const [supported] = useState(() => Boolean(getRecognition()));
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState("");
  const recRef = useRef(null);
  const finalRef = useRef("");
  const interimRef = useRef("");
  const timers = useRef({ silence: null, max: null, settle: null });
  const onResultRef = useRef(onResult);
  const langRef = useRef(language);

  // Keep the latest callback and language in refs so the recognition handlers never see stale values.
  useEffect(() => {
    onResultRef.current = onResult;
    langRef.current = language;
  }, [onResult, language]);

  const clearTimers = () => {
    clearTimeout(timers.current.silence);
    clearTimeout(timers.current.max);
    clearTimeout(timers.current.settle);
  };

  // Hand over the words and shut the recogniser down for good.
  const deliver = useCallback(() => {
    const rec = recRef.current;
    if (!rec) return;
    recRef.current = null;
    clearTimers();
    const text = `${finalRef.current}${interimRef.current}`.replace(/\s+/g, " ").trim();
    finalRef.current = "";
    interimRef.current = "";
    rec.onresult = null;
    rec.onend = null;
    rec.onerror = null;
    try {
      rec.abort();
    } catch {
      /* already stopped */
    }
    setListening(false);
    setInterim("");
    if (text) onResultRef.current?.(text);
    else setError(recognitionErrorMessage("no-speech", langRef.current));
  }, []);

  const stop = useCallback(() => {
    const rec = recRef.current;
    if (!rec || timers.current.settle) return;           // not listening, or already stopping
    setListening(false);
    clearTimeout(timers.current.silence);
    clearTimeout(timers.current.max);
    try {
      rec.stop();                       // asks for the last words ...
    } catch {
      /* ignore */
    }
    clearTimeout(timers.current.settle);
    timers.current.settle = setTimeout(deliver, LISTEN.settle);   // ... but never waits longer than this
  }, [deliver]);

  const armSilence = useCallback(
    (ms) => {
      clearTimeout(timers.current.silence);
      timers.current.silence = setTimeout(stop, ms);
    },
    [stop]
  );

  const start = useCallback(() => {
    const SR = getRecognition();
    if (!SR || recRef.current) return;
    setError("");
    finalRef.current = "";
    interimRef.current = "";
    setInterim("");
    const rec = new SR();
    rec.lang = RECOGNITION_LANG[langRef.current] || RECOGNITION_LANG.en;
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.onresult = (event) => {
      let fin = "";
      let tmp = "";
      for (let i = 0; i < event.results.length; i += 1) {
        const r = event.results[i];
        if (r.isFinal) fin += `${r[0].transcript} `;
        else tmp += r[0].transcript;
      }
      finalRef.current = fin;
      interimRef.current = tmp;
      setInterim(`${fin}${tmp}`.trim());
      if (timers.current.settle) return;                  // already stopping: do not wait for more
      armSilence(LISTEN.silenceAfterWords);
    };
    rec.onerror = (event) => {
      if (event.error === "aborted") return;
      if (event.error === "no-speech") return;            // handled by deliver(): "I did not hear anything"
      setError(recognitionErrorMessage(event.error, langRef.current));
    };
    rec.onend = deliver;                                   // the browser ended it by itself
    try {
      rec.start();
      recRef.current = rec;
      setListening(true);
      clearTimers();
      timers.current.settle = null;
      armSilence(LISTEN.silenceNoWords);
      timers.current.max = setTimeout(stop, LISTEN.maxListen);
    } catch {
      setError(recognitionErrorMessage("audio-capture", langRef.current));
    }
  }, [armSilence, deliver, stop]);

  // On unmount only: clear timers and abort recognition without letting its onend handler run.
  useEffect(
    () => () => {
      clearTimers();
      const rec = recRef.current;
      recRef.current = null;
      if (rec) {
        rec.onend = null;
        rec.abort();
      }
    },
    []
  );

  return { supported, listening, interim, error, clearError: () => setError(""), start, stop };
}

// ----------------------------------------------------------------- speaking

// One entry per role. `gender` picks among the installed voices; when the
// machine has only one voice, pitch and rate still make the roles differ.
const VOICE_PROFILE = {
  judge: { gender: "male", pitch: 0.7, rate: 0.92 },
  witness: { gender: "male", pitch: 1.12, rate: 1.0 },
  client: { gender: "female", pitch: 1.05, rate: 0.98 },
  counsel: { gender: "female", pitch: 0.82, rate: 1.06 },
  reader: { gender: "female", pitch: 1.3, rate: 1.05 },
  opposing_party: { gender: "male", pitch: 0.95, rate: 1.02 },        // the court reader's scripted announcements
};
const FEMALE = /female|zira|samantha|aria|jenny|hazel|susan|libby|sonia|natasha|catherine|karen|moira|tessa|fiona|victoria|heera|ava|emma|uzma/i;
const MALE = /\bmale\b|david|mark|guy|ryan|james|george|daniel|alex|thomas|oliver|fred|ravi|rishi|liam|asad/i;

const allVoices = () =>
  typeof window === "undefined" || !("speechSynthesis" in window) ? [] : window.speechSynthesis.getVoices();

// The voices installed for a language ("en" or "ur"). Empty means none.
export const voicesFor = (language) => {
  const all = allVoices();
  if (language === "ur") return all.filter((v) => /^ur/i.test(v.lang) || /urdu/i.test(v.name));
  return all.filter((v) => /^en/i.test(v.lang));
};

export const hasVoiceFor = (language) => voicesFor(language).length > 0;

export function pickVoice(role, language = "en") {
  const voices = voicesFor(language);
  if (!voices.length) return null;
  const profile = VOICE_PROFILE[role] || VOICE_PROFILE.witness;
  const wanted = profile.gender === "female" ? FEMALE : MALE;
  const other = profile.gender === "female" ? MALE : FEMALE;
  const roles = Object.keys(VOICE_PROFILE);
  const pool = voices.filter((v) => wanted.test(v.name) && !other.test(v.name));
  const list = pool.length ? pool : voices;
  // Two roles of the same gender take different voices when the machine has them.
  const sameGender = roles.filter((r) => VOICE_PROFILE[r].gender === profile.gender);
  return list[Math.min(sameGender.indexOf(role), list.length - 1)] || list[0];
}

/**
 * Speak `text` in a voice for `role`. Returns false when nothing was spoken
 * (no speech support, or no Urdu voice installed): the caller then says so.
 */
export function speak(text, role, { language = "en", onEnd } = {}) {
  if (typeof window === "undefined" || !("speechSynthesis" in window) || !text) return false;
  const voice = pickVoice(role, language);
  if (language === "ur" && !voice) return false;           // never read Urdu text in an English voice
  const synth = window.speechSynthesis;
  synth.cancel();
  const profile = VOICE_PROFILE[role] || VOICE_PROFILE.witness;
  const utterance = new SpeechSynthesisUtterance(text);
  if (voice) {
    utterance.voice = voice;
    utterance.lang = voice.lang;
  } else {
    utterance.lang = "en-US";
  }
  utterance.pitch = profile.pitch;
  utterance.rate = profile.rate;
  utterance.onend = () => onEnd?.();
  utterance.onerror = () => onEnd?.();
  synth.speak(utterance);
  return true;
}

export function stopSpeaking() {
  stopAudio();
  if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
}

// Chrome fills the voice list after the page loads; callers re-render on this.
export function onVoicesChanged(callback) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return () => {};
  const synth = window.speechSynthesis;
  synth.addEventListener?.("voiceschanged", callback);
  return () => synth.removeEventListener?.("voiceschanged", callback);
}

// ----------------------------------------------------- the second speech path: record, then Whisper on the server

export const SPEECH_PATH_KEY = "legalease.sim.speechPath";
export const readSpeechPath = () => {
  try {
    return localStorage.getItem(SPEECH_PATH_KEY) === "whisper" ? "whisper" : "chrome";
  } catch {
    return "chrome";
  }
};
export const writeSpeechPath = (value) => {
  try {
    localStorage.setItem(SPEECH_PATH_KEY, value);
  } catch {
    /* not remembered */
  }
};

export const recordingSupported = () =>
  typeof navigator !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia) && typeof window.MediaRecorder !== "undefined";

/**
 * Hold-to-talk by recording: start() on press, stop() on release or "Done speaking". The audio is sent to the
 * server (POST /simulator/transcribe: Whisper large-v3 on Groq, with the Urdu legal glossary) and the words go
 * to the editable box. Never records for more than 30 s. Same shape as useSpeechRecognition, plus `busy`.
 */
export function useWhisperRecognition({ onResult, language = "en" }) {
  const [supported] = useState(recordingSupported);
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const recRef = useRef(null);
  const streamRef = useRef(null);
  const chunksRef = useRef([]);
  const maxTimer = useRef(null);
  const startingRef = useRef(false);
  const stopAskedRef = useRef(false);
  const onResultRef = useRef(onResult);
  const langRef = useRef(language);

  // Keep the latest callback and language in refs so the recorder handlers never see stale values.
  useEffect(() => {
    onResultRef.current = onResult;
    langRef.current = language;
  }, [onResult, language]);

  const release = () => {
    clearTimeout(maxTimer.current);
    streamRef.current?.getTracks().forEach((t) => t.stop());   // the microphone is released at once
    streamRef.current = null;
  };

  const stop = useCallback(() => {
    stopAskedRef.current = true;
    const rec = recRef.current;
    if (rec && rec.state !== "inactive") rec.stop();
  }, []);

  const start = useCallback(async () => {
    if (!recordingSupported() || recRef.current || startingRef.current) return;
    setError("");
    startingRef.current = true;
    stopAskedRef.current = false;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const rec = new MediaRecorder(stream);
      chunksRef.current = [];
      rec.ondataavailable = (e) => e.data?.size && chunksRef.current.push(e.data);
      rec.onstop = async () => {
        recRef.current = null;
        release();
        setListening(false);
        const blob = new Blob(chunksRef.current, { type: rec.mimeType || "audio/webm" });
        chunksRef.current = [];
        if (blob.size < 800) {
          setError(recognitionErrorMessage("no-speech", langRef.current));
          return;
        }
        setBusy(true);
        try {
          const out = await simulatorApi.transcribe(blob, langRef.current, blob.type.includes("ogg") ? "speech.ogg" : "speech.webm");
          if (out.text) onResultRef.current?.(out.text, { changes: out.changes, raw: out.raw, path: "whisper" });
          else setError(recognitionErrorMessage("no-speech", langRef.current));
        } catch (e) {
          const m = e?.response?.data?.error;
          setError(
            `${m?.message || "The server could not transcribe that."} ${m?.hint || "Switch to browser recognition, or type your answer."}`
          );
        } finally {
          setBusy(false);
        }
      };
      recRef.current = rec;
      rec.start();
      setListening(true);
      maxTimer.current = setTimeout(stop, LISTEN.maxListen);       // never records for more than 30 s
      if (stopAskedRef.current) stop();                            // released before the microphone was ready
    } catch (e) {
      release();
      setError(recognitionErrorMessage(e?.name === "NotFoundError" ? "audio-capture" : "not-allowed", langRef.current));
    } finally {
      startingRef.current = false;
    }
  }, [stop]);

  // On unmount only: stop any recording and release the microphone.
  useEffect(
    () => () => {
      const rec = recRef.current;
      if (rec) {
        rec.onstop = null;
        if (rec.state !== "inactive") rec.stop();
      }
      release();
    },
    []
  );

  return { supported, listening, interim: listening ? "Recording…" : "", busy, error, clearError: () => setError(""), start, stop };
}

/** Both paths behind one interface: `path` is "chrome" (the browser's recognition) or "whisper" (server). */
export function useSpeechInput({ path, onResult, language }) {
  const chrome = useSpeechRecognition({ onResult, language });
  const whisper = useWhisperRecognition({ onResult, language });
  return path === "whisper" ? { ...whisper, path } : { ...chrome, busy: false, path };
}
