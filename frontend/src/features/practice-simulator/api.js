// Practice Simulator API calls (scenarios, sessions, hearings, turns, hints, transcription, case briefs, reports, progress) and apiError().
import client from "@/api/client";
import { ENDPOINTS } from "@/api/endpoints";

// Turns, hints and feedback wait for the language model: allow up to 90 s.
const MODEL_TIMEOUT = { timeout: 90_000 };

export const simulatorApi = {
  scenarios: (params = {}) =>
    client.get(ENDPOINTS.simulator.scenarios, { params }).then((r) => r.data),
  start: ({ scenarioId, language = "en", hotseat = false }) =>
    client.post(ENDPOINTS.simulator.sessions, { scenario_id: scenarioId, language, hotseat }).then((r) => r.data),
  // Whisper path: the recorded audio goes to the server; the words (and what the glossary fixed) come back.
  transcribe: (blob, language, filename = "speech.webm") => {
    const form = new FormData();
    form.append("file", blob, filename);
    form.append("language", language);
    return client
      .post(ENDPOINTS.simulator.transcribe, form, { timeout: 60_000, headers: { "Content-Type": "multipart/form-data" } })
      .then((r) => r.data);
  },
  cases: () => client.get(ENDPOINTS.simulator.cases).then((r) => r.data),
  startHearing: ({ hearingId, side, stage, witnessId, strictness, language }) =>
    client
      .post(ENDPOINTS.simulator.hearings, { hearing_id: hearingId, side, stage, witness_id: witnessId, strictness, language })
      .then((r) => r.data),
  // A real case (assigned lawyer only): build or read the hearing brief, then start the courtroom from it.
  buildCaseBrief: ({ caseId, mySide, notes, refresh = false }) =>
    client
      .post(ENDPOINTS.simulator.caseBriefs, { case_id: caseId, my_side: mySide, notes, refresh }, MODEL_TIMEOUT)
      .then((r) => r.data),
  caseBrief: (caseId) => client.get(ENDPOINTS.simulator.caseBrief(caseId)).then((r) => r.data),
  startCaseHearing: (caseId, { stage = "called", strictness, language = "en" } = {}) =>
    client.post(ENDPOINTS.simulator.caseHearing(caseId), { stage, strictness, language }).then((r) => r.data),
  // Move a hearing on: stage is "witnesses" (with witnessId), "final_arguments" or "order" (a model call).
  advance: (id, stage, witnessId) =>
    client.post(ENDPOINTS.simulator.stage(id), { stage, witness_id: witnessId }, MODEL_TIMEOUT).then((r) => r.data),
  setLanguage: (id, language) =>
    client.patch(ENDPOINTS.simulator.language(id), { language }).then((r) => r.data),
  session: (id) => client.get(ENDPOINTS.simulator.session(id)).then((r) => r.data),
  // participant: "a" or "b" in two-lawyer mode, left out otherwise
  sendTurn: (id, text, participant) =>
    client.post(ENDPOINTS.simulator.turns(id), participant ? { text, participant } : { text }, MODEL_TIMEOUT).then((r) => r.data),
  hint: (id) => client.post(ENDPOINTS.simulator.hint(id), null, MODEL_TIMEOUT).then((r) => r.data),
  end: (id) => client.post(ENDPOINTS.simulator.end(id), null, MODEL_TIMEOUT).then((r) => r.data),
  report: (id) => client.get(ENDPOINTS.simulator.report(id), MODEL_TIMEOUT).then((r) => r.data),
  progress: (studentId) => client.get(ENDPOINTS.simulator.progress(studentId)).then((r) => r.data),
};

// The backend's error shape is { error: { code, message, hint } }.
export const apiError = (e, fallback = "Something went wrong.") => ({
  code: e?.response?.data?.error?.code || "",
  message: e?.response?.data?.error?.message || fallback,
  hint: e?.response?.data?.error?.hint || "",
  status: e?.response?.status || 0,
});
