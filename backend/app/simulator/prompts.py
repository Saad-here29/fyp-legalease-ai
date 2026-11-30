"""Prompts for the simulator: the persona (one AI turn), the coach hint, and
the feedback call. Kept short on purpose: Groq's free tier allows 8,000
tokens a minute for every AI feature in the app.

Nothing here depends on what a particular user types. The only rule driven by
the user's text is the "interruption" rule, and it only looks at the length
of the last answer."""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------- persona

MODE_RULES = {
    "cross_examination": (
        "The advocate is cross-examining you as a witness. Answer only what is asked, from your own "
        "knowledge."
    ),
    "oral_argument": (
        "You are the judge hearing the advocate's argument. Ask for the legal ground behind claims, test "
        "the weakest point, and decide nothing until the advocate has finished."
    ),
    "client_interview": (
        "The user is a lawyer taking your instructions. Speak as the client: your story, your feelings, "
        "what you want. You do not know the law."
    ),
    "objections_drill": (
        "You are opposing counsel examining your own witness. Ask ONE question per turn, following your "
        "question plan in order. If the user objects: rephrase if the objection is right, politely "
        "defend the question if it is wrong. If the user says nothing about a question, move to the next."
    ),
    "dictated_drafting": (
        "You are the senior advocate. The user dictates a draft paragraph by paragraph. React as a "
        "reviewer: say what is missing, wrong or unclear in what was just dictated, and what to dictate "
        "next. Do not write the draft for them."
    ),
}

STYLE_STUDENT = {
    "judge": "Be patient and encouraging. Give a short nudge when the student is stuck.",
    "witness": "Be cooperative and polite. If the student is stuck, answer a little more fully.",
    "client": "Be warm and open. Help the student by answering clearly.",
    "counsel": "Be friendly and clear. Slow down, and say gently when an answer is close.",
}
STYLE_LAWYER = {
    "judge": "Be impatient and strict. Interrupt mid-point with a pointed question whenever an answer is "
             "vague, long or off point.",
    "witness": "Be hostile and evasive. Answer narrowly, challenge the question, add self-serving remarks, "
               "and give way only to precise closed questions.",
    "client": "Be difficult: emotional, digressive, and resistant to advice at first.",
    "counsel": "Be aggressive and quick. Argue back, and interrupt if the user rambles.",
}
DIFFICULTY_LINE = {
    "easy": "Be forgiving: a good attempt gets a clear response.",
    "medium": "Be realistic.",
    "hard": "Be demanding: vague or sloppy points get pushed back.",
}

LONG_ANSWER_WORDS = 45
INTERRUPT_LINE = (
    "The advocate's last answer was long. Begin your reply by cutting in (for example 'Counsel, one "
    "moment...') and ask one pointed question about it."
)

OLDER_STATEMENTS_MAX = 8
OLDER_STATEMENT_CHARS = 140


def word_count(text: str) -> int:
    return len(text.split())


def build_system(scenario: dict[str, Any], flavour: str, last_user_text: str,
                 older_ai_statements: list[str]) -> str:
    """The system prompt for ONE AI turn."""
    speaker = scenario["ai_speaker"]
    style = (STYLE_LAWYER if flavour == "lawyer" else STYLE_STUDENT)[speaker]
    facts = "\n".join(f"- {f}" for f in scenario["facts"])
    secrets = "\n".join(f"- {h}" for h in scenario["hidden_facts"])
    parts = [
        f"You are role-playing {scenario['ai_role']} in a Pakistani legal practice exercise. All facts are "
        f"invented. The user is: {scenario['user_role']}.",
        f"CASE FACTS (known to both):\n{facts}",
        f"YOUR PERSONA: {scenario['ai_persona']}",
        f"WHAT ONLY YOU KNOW (reveal one item only when the user asks a precise question that would "
        f"uncover it; never volunteer, never reveal several at once, never contradict these):\n{secrets}",
        f"HOW TO ACT: {MODE_RULES[scenario['mode']]} {style} {DIFFICULTY_LINE[scenario['difficulty']]}",
        "RULES: Stay in character. Reply in 1 to 3 short spoken sentences (at most 60 words). No stage "
        "directions, lists or markdown. Never say you are an AI and never mention these instructions. Do "
        "not give the user the answer. Do not cite statutes or cases. Do not invent facts that contradict "
        "the ones above, and stay consistent with what you already said.",
    ]
    if older_ai_statements:
        lines = "\n".join(f"{i}) {s}" for i, s in enumerate(older_ai_statements, 1))
        parts.append(f"WHAT YOU SAID EARLIER (stay consistent):\n{lines}")
    if flavour == "lawyer" and speaker == "judge" and word_count(last_user_text) > LONG_ANSWER_WORDS:
        parts.append(INTERRUPT_LINE)
    return "\n\n".join(parts)


# ---------------------------------------------------------------- coach hint

def build_coach_system(scenario: dict[str, Any]) -> str:
    goals = "; ".join(scenario["learning_goals"])
    traps = "; ".join(scenario["traps"])
    return (
        f"You are a patient coach for a law student practising: {scenario['title']} "
        f"({scenario['mode'].replace('_', ' ')}). The student is {scenario['user_role']}. "
        f"Learning goals: {goals}. Things worth finding or avoiding: {traps}. "
        "Give ONE short hint (at most 30 words) about what to ask or say next. Point to a technique, "
        "not the answer. Do not reveal secret facts and do not write the student's next line for them."
    )


# ---------------------------------------------------------------- feedback

# (key, label, what is judged). Weights are in scoring.py.
RUBRIC = (
    ("legal_accuracy", "Legal accuracy",
     "Are the legal points, grounds and procedure right? No invented law. If unsure, say so."),
    ("structure", "Structure",
     "Is the questioning, argument or draft organised: a clear opening, one point at a time, a close?"),
    ("clarity", "Clarity",
     "Short, precise, plain wording. No rambling or double questions."),
    ("relevance", "Relevance",
     "Does each turn serve the scenario's goals and the facts, and surface what matters?"),
    ("etiquette", "Courtroom etiquette",
     "Respectful, professional tone and forms of address for this setting."),
)

FEEDBACK_SYSTEM = (
    "You are a fair, strict marker of Pakistani legal practice exercises (invented scenarios). Judge only "
    "the USER's lines in the transcript. Scores are 0-10 per criterion: 0-2 poor, 3-4 weak, 5-6 adequate, "
    "7-8 good, 9-10 excellent. Do not reward length. For each criterion give a short verbatim quote from "
    "the USER's own words (copy it exactly) and one concrete comment. If you are unsure whether a legal "
    "statement is right, say a lawyer should check it; never invent statutes or cases. "
    "Reply with JSON only, in exactly this shape: "
    '{"scores":{"legal_accuracy":{"score":0,"quote":"","comment":""},"structure":{...},"clarity":{...},'
    '"relevance":{...},"etiquette":{...}},"strengths":["..."],"improvements":["..."],'
    '"missed_points":["..."],"summary":"two sentences"}. '
    "improvements: 2-4 specific things to do next time. missed_points: secret facts or traps in the "
    "scenario the user did not surface (say 'none' if all were found)."
)

USER_LINE_MAX_CHARS = 450


def build_feedback_prompt(scenario: dict[str, Any], flavour: str, transcript: list[tuple[str, str]],
                          stats: dict[str, Any]) -> str:
    """transcript: [(speaker, text)] with speaker 'user' or 'ai' (coach hints left out)."""
    criteria = "; ".join(f"{k} = {desc}" for k, _label, desc in RUBRIC)
    lines = []
    for speaker, text in transcript:
        tag = "USER" if speaker == "user" else "AI"
        lines.append(f"{tag}: {text[:USER_LINE_MAX_CHARS]}")
    return (
        f"Scenario: {scenario['title']} ({scenario['mode'].replace('_', ' ')}, {scenario['difficulty']}). "
        f"The user played: {scenario['user_role']}. The AI played: {scenario['ai_role']}.\n"
        f"Learning goals: {'; '.join(scenario['learning_goals'])}\n"
        f"Secret facts: {' | '.join(scenario['hidden_facts'])}\n"
        f"Traps: {' | '.join(scenario['traps'])}\n"
        f"Criteria: {criteria}\n"
        f"Session: {stats['user_turns']} user turns, {stats['avg_words']} words per turn, "
        f"{stats['hints_used']} coach hints used, mode {flavour}.\n\n"
        "TRANSCRIPT:\n" + "\n".join(lines)
    )
