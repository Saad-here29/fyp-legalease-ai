// Labels and small helpers shared by the Practice Simulator screens.

export const AREA_LABEL = {
  civil: "Civil",
  criminal: "Criminal",
  commercial: "Commercial",
  family: "Family",
  evidence: "Evidence",
  drafting: "Drafting",
};

export const DIFFICULTY_LABEL = { easy: "Easy", medium: "Medium", hard: "Hard" };

// Who the AI plays decides the voice (speech.js) and the label in the transcript.
export const SPEAKER_LABEL = { judge: "Judge", witness: "Witness", client: "Client", counsel: "Counsel" };

export const CRITERIA_ORDER = ["legal_accuracy", "structure", "clarity", "relevance", "etiquette"];

export const clock = (seconds) => {
  const s = Math.max(0, Math.round(seconds ?? 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

export const fmtWhen = (iso) =>
  iso
    ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : "";

export const BAND_TAG = {
  Strong: "ds-tag-pass",
  Good: "ds-tag-pass",
  Developing: "ds-tag-review",
  "Needs work": "ds-tag-fail",
  "Not scored": "ds-tag-neutral",
};
