// Labels and small helpers shared by the Practice Simulator screens.

export const TOPIC_LABEL = {
  khula_dissolution: "Khula and dissolution",
  maintenance: "Maintenance",
  custody_guardianship: "Custody and guardianship",
  dower_dowry: "Dower and dowry",
  talaq: "Talaq procedure",
  second_marriage: "Second marriage",
  inheritance: "Inheritance",
  restitution_conjugal_rights: "Restitution of conjugal rights",
};

export const DIFFICULTY_LABEL = { easy: "Easy", medium: "Medium", hard: "Hard" };

// Who the AI plays decides the voice (speech.js) and the label in the transcript.
// In oral argument the judge also speaks as the other side's counsel.
export const SPEAKER_LABEL = { judge: "Judge", witness: "Witness", client: "Client", counsel: "Opposing counsel" };

export const LANGUAGE_LABEL = { en: "English", ur: "اردو" };

// True when most letters are Arabic script: Urdu text is shown right to left in Nastaliq.
export const isUrdu = (text) => {
  const letters = (text || "").replace(/[^\p{L}]/gu, "");
  return letters.length > 0 && (letters.match(/[؀-ۿ]/g) || []).length > letters.length / 2;
};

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
