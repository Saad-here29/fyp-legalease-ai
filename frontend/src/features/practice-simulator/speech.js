import { useCallback, useEffect, useRef, useState } from "react";

// Voice for the Practice Simulator, using the browser's Web Speech API only:
// SpeechRecognition for the microphone and speechSynthesis for the AI's voice.
// Nothing is sent to LegalEase except the recognised text. English only.
//
// Recognition works in Chrome and Edge (they send the audio to the browser
// vendor's speech service, so it needs the internet). Firefox has no
// SpeechRecognition. Every failure falls back to typing.

const RECOGNITION_LANG = "en-GB";

const getRecognition = () =>
  typeof window === "undefined" ? null : window.SpeechRecognition || window.webkitSpeechRecognition || null;

export const voiceSupport = () => ({
  recognition: Boolean(getRecognition()),
  synthesis: typeof window !== "undefined" && "speechSynthesis" in window,
});

// A plain-words message for each way recognition can fail.
export const recognitionErrorMessage = (code) => {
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
      return "This browser cannot recognise English speech. Type your answer instead.";
    default:
      return "Voice input stopped working. Type your answer instead.";
  }
};

/**
 * Push-to-talk recognition. start() on press, stop() on release; onResult(text)
 * gets the whole utterance once the browser has finished. Returns state for the UI.
 */
export function useSpeechRecognition({ onResult }) {
  const [supported] = useState(() => Boolean(getRecognition()));
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState("");
  const recRef = useRef(null);
  const finalRef = useRef("");
  const interimRef = useRef("");
  const onResultRef = useRef(onResult);

  useEffect(() => {
    onResultRef.current = onResult;
  }, [onResult]);

  const start = useCallback(() => {
    const SR = getRecognition();
    if (!SR || recRef.current) return;
    setError("");
    finalRef.current = "";
    interimRef.current = "";
    setInterim("");
    const rec = new SR();
    rec.lang = RECOGNITION_LANG;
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
    };
    rec.onerror = (event) => {
      if (event.error !== "aborted") setError(recognitionErrorMessage(event.error));
    };
    rec.onend = () => {
      recRef.current = null;
      setListening(false);
      const text = `${finalRef.current}${interimRef.current}`.replace(/\s+/g, " ").trim();
      finalRef.current = "";
      interimRef.current = "";
      setInterim("");
      if (text) onResultRef.current?.(text);
    };
    try {
      rec.start();
      recRef.current = rec;
      setListening(true);
    } catch {
      setError(recognitionErrorMessage("audio-capture"));
    }
  }, []);

  const stop = useCallback(() => {
    recRef.current?.stop();
  }, []);

  useEffect(
    () => () => {
      const rec = recRef.current;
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

// One entry per role. `gender` picks among the installed English voices; when
// the machine has only one voice, pitch and rate still make the roles differ.
const VOICE_PROFILE = {
  judge: { gender: "male", pitch: 0.7, rate: 0.92 },
  witness: { gender: "male", pitch: 1.12, rate: 1.0 },
  client: { gender: "female", pitch: 1.05, rate: 0.98 },
  counsel: { gender: "female", pitch: 0.82, rate: 1.06 },
};
const FEMALE = /female|zira|samantha|aria|jenny|hazel|susan|libby|sonia|natasha|catherine|karen|moira|tessa|fiona|victoria|heera|ava|emma/i;
const MALE = /\bmale\b|david|mark|guy|ryan|james|george|daniel|alex|thomas|oliver|fred|ravi|rishi|liam/i;

let voicesCache = [];
const loadVoices = () => {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return [];
  const all = window.speechSynthesis.getVoices();
  if (all.length) voicesCache = all.filter((v) => /^en/i.test(v.lang));
  return voicesCache;
};

export function pickVoice(role) {
  const voices = loadVoices();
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

export function speak(text, role, { onEnd } = {}) {
  if (typeof window === "undefined" || !("speechSynthesis" in window) || !text) return;
  const synth = window.speechSynthesis;
  synth.cancel();
  const profile = VOICE_PROFILE[role] || VOICE_PROFILE.witness;
  const utterance = new SpeechSynthesisUtterance(text);
  const voice = pickVoice(role);
  if (voice) {
    utterance.voice = voice;
    utterance.lang = voice.lang;
  } else {
    utterance.lang = "en-GB";
  }
  utterance.pitch = profile.pitch;
  utterance.rate = profile.rate;
  utterance.onend = () => onEnd?.();
  utterance.onerror = () => onEnd?.();
  synth.speak(utterance);
}

export function stopSpeaking() {
  if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
}

// Chrome fills the voice list after the page loads; keep the cache fresh.
if (typeof window !== "undefined" && "speechSynthesis" in window) {
  window.speechSynthesis.addEventListener?.("voiceschanged", loadVoices);
}
