// Which seats the courtroom has for a scenario, what their name plates say, and who answers from where.

const nameAfterColon = (role) => /:\s*([^,]+)/.exec(role || "")?.[1]?.trim() || "";
const judgeName = (role) => /Judge\s+([^,]+)/.exec(role || "")?.[1]?.trim() || "";
const shortRole = (role) => (role || "").replace(/\s*\(.*?\)\s*/g, "").trim();

// Which seats exist for this scenario, and what the name plates say.
export function buildSeats(scenario, hotseat, participants) {
  const mode = scenario.mode;
  const hearing = mode === "oral_argument";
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
      plate: mode === "cross_examination" ? [aiName || "Witness", "Witness"] : ["Witness box", hearing ? "empty" : ""],
      dim: interview,
      empty: mode !== "cross_examination",
    },
  };
}

// The seat that answers for each kind of AI speaker.
export const seatForPersona = (persona) =>
  ({ judge: "judge", counsel: "opposing", witness: "witness", client: "userClient" })[persona] || "judge";
