// Which seats the courtroom has for a scenario, what their name plates say, and who answers from where.

const nameAfterColon = (role) => /:\s*([^,]+)/.exec(role || "")?.[1]?.trim() || "";
const judgeName = (role) => /Judge\s+([^,]+)/.exec(role || "")?.[1]?.trim() || "";
const shortRole = (role) => (role || "").replace(/\s*\(.*?\)\s*/g, "").trim();

// Which seats exist for this scenario, and what the name plates say.
export function buildSeats(scenario, hotseat, participants, hearingInfo) {
  if (hearingInfo) return hearingSeats(hearingInfo);
  const mode = scenario.mode;
  const isHearingMode = mode === "oral_argument";
  const interview = mode === "client_interview";
  const a = participants?.[0];
  const b = participants?.[1];
  const aiName = nameAfterColon(scenario.ai_role);
  return {
    judge: { plate: ["Judge", judgeName(scenario.ai_role)], dim: interview, empty: false },
    reader: { plate: ["Court reader", "scripted"], dim: interview, empty: false },
    userCounsel: {
      plate: hotseat ? [a.label, shortRole(a.role)] : ["You", shortRole(scenario.user_role)],
      dim: false,
    },
    userClient: {
      plate: interview ? [aiName || "Client", "Client"] : [hotseat ? "Client of A" : "Your client", ""],
      dim: false,
      small: !interview,
    },
    opposing: {
      plate: hotseat ? [b.label, shortRole(b.role)] : ["Opposing counsel", shortRole(scenario.opposing_role) || ""],
      dim: interview,
      empty: false,
    },
    opposingClient: { plate: ["Client of B", ""], dim: false, small: true, show: hotseat },
    witness: {
      plate: mode === "cross_examination" ? [aiName || "Witness", "Witness"] : ["Witness box", isHearingMode ? "empty" : ""],
      dim: interview,
      empty: mode !== "cross_examination",
    },
  };
}

// The seat that answers for each kind of AI speaker.
export const seatForPersona = (persona) =>
  ({
    judge: "judge", counsel: "opposing", witness: "witness", client: "userClient", reader: "reader", party: "opposingClient",
  })[persona] || "judge";

// A courtroom hearing: every seat has a real person (from the case's cast). The witness box is occupied
// only while a witness is being examined.
function hearingSeats(h) {
  const c = h.cast;
  const inBox = h.stage === "witnesses" ? c.witnesses.find((w) => w.id === h.witness_id) : null;
  return {
    judge: { plate: [c.judge.name, ""], dim: false, empty: false },
    reader: { plate: ["Court reader", "scripted"], dim: false, empty: false },
    userCounsel: { plate: ["You", "Counsel"], dim: false },
    userClient: { plate: [c.my_client.name, "Your client"], dim: false, small: true },
    opposing: { plate: [c.opposing_counsel.name, "Opposing counsel"], dim: false, empty: false },
    opposingClient: { plate: [c.opposing_party.name, "Opposing party"], dim: false, small: true },
    witness: { plate: inBox ? [inBox.name, inBox.relation] : ["Witness box", "empty"], dim: false, empty: !inBox },
  };
}
