"""Prompts for the simulator: the persona (one AI turn), the coach hint, and
the feedback call. Kept short on purpose: Groq's free tier allows 8,000
tokens a minute for every AI feature in the app.

Nothing here depends on what a particular user types. The only rules driven
by the user's text are the "interruption" rule (it only counts the words of
the last answer) and the "first exchange" reconciliation rule (it only counts
the turn number)."""

from __future__ import annotations

from typing import Any

from app.simulator import facts as fact_select
from app.simulator.grounding import CITING_ROLES, Authority

# ---------------------------------------------------------------- persona

MODE_RULES = {
    "cross_examination": (
        "The advocate is cross-examining you as a witness. Answer only what is asked, from your own "
        "knowledge."
    ),
    "examination_in_chief": (
        "The advocate who called you is questioning you. Answer fully but briefly, from your own knowledge only."
    ),
    "oral_argument": (
        "You are the family court judge hearing the advocate. You also speak for the OTHER side's "
        "counsel when you put one of their points. Ask for the legal ground behind claims and test the "
        "weakest point. If the advocate says 'Objection', rule on it at once: sustained or overruled, with a "
        "one-line reason. Decide nothing until the advocate has finished."
    ),
    "client_interview": (
        "The user is a lawyer taking your instructions. Speak as the client: your story, your feelings, "
        "what you want. You do not know the law."
    ),
}

STYLE_STUDENT = {
    "judge": "Be patient and encouraging. Give a short nudge when the student is stuck.",
    "witness": "Be cooperative and polite. If the student is stuck, answer a little more fully.",
    "client": "Be warm and open. Help the student by answering clearly.",
    "counsel": "Be friendly and clear.",
}
STYLE_LAWYER = {
    "judge": "Be impatient and strict. Interrupt mid-point with a pointed question whenever an answer is "
             "vague, long or off point.",
    "witness": "Be hostile and evasive. Answer narrowly, challenge the question, add self-serving remarks, "
               "and give way only to precise closed questions.",
    "client": "Be difficult: emotional, digressive, and resistant to advice at first.",
    "counsel": "Be aggressive and quick. Argue back.",
}
DIFFICULTY_LINE = {
    "easy": "Be forgiving: a good attempt gets a clear response.",
    "medium": "Be realistic.",
    "hard": "Be demanding: vague or sloppy points get pushed back.",
}

# What the AI says when asked something its fact sheet does not cover.
UNKNOWN_REPLY = {
    ("en", "witness"): "I don't remember.",
    ("en", "client"): "I don't remember.",
    ("en", "judge"): "That is not in the file before me.",
    ("en", "counsel"): "I don't have that in my file.",
    ("ur", "witness"): "مجھے یاد نہیں۔",
    ("ur", "client"): "مجھے یاد نہیں۔",
    ("ur", "judge"): "یہ ریکارڈ پر نہیں ہے۔",
    ("ur", "counsel"): "یہ میری فائل میں نہیں ہے۔",
}

LANGUAGE_RULE = {
    "en": "LANGUAGE: reply in English.",
    "ur": (
        "LANGUAGE: reply in simple spoken Pakistani Urdu, written in Urdu script (never Roman Urdu). "
        "The user may write Urdu in Roman letters (for example 'mehr', 'nafaqa'): understand it, and always answer in "
        "Urdu script. Use 1 or 2 short sentences, at most 35 words. Keep terms such as FIR, affidavit, court, notice "
        "and nikahnama in English letters, as people say them. Keep any JUDGE: or OPPOSING COUNSEL: tag in "
        "English."
    ),
}
# Reply length by who speaks. The judge and the other side's counsel are the shortest.
LENGTH_RULE = {
    ("en", "talker"): "Reply in 1 to 3 short spoken sentences (at most 60 words).",
    ("ur", "talker"): "Reply in 1 or 2 short spoken sentences.",
    ("en", "bench"): "Reply in at most 2 short sentences (at most 40 words). Ask one thing only.",
    ("ur", "bench"): "Reply in at most 2 short sentences. Ask one thing only.",
}
BENCH_ROLES = ("judge", "counsel")

LONG_ANSWER_WORDS = 45
INTERRUPT_LINE = (
    "The advocate's last answer was long. Begin your reply by cutting in (for example 'Counsel, one "
    "moment...') and ask one pointed question about it."
)
RECONCILE_LINE = (
    "This is the first exchange. A family court must first try for reconciliation. React to what the "
    "advocate said about reconciliation (ask what steps were taken, or whether the client would try "
    "again). Invite the arguments only if reconciliation is clearly not possible."
)
SPEAKER_TAG_LINE = (
    "Start your reply with the tag JUDGE: when you speak as the judge, or OPPOSING COUNSEL: when you put "
    "the other side's point. Use OPPOSING COUNSEL about one turn in three, and never both in one reply."
)

HOTSEAT_RULE = (
    "You are the judge ONLY; never speak as counsel and never argue for either side. Two real lawyers take "
    "turns; every line you receive starts with [Lawyer A] or [Lawyer B]. Address the lawyer who just spoke "
    "(for example 'Counsel for the wife'), ask pointed questions, keep order, and rule on any objection at "
    "once: sustained or overruled, with a one-line reason. Be even-handed: give the other side its turn."
)
HOTSEAT_OPENING = {"en": "Both counsel, please attend. ", "ur": "دونوں وکلا توجہ فرمائیں۔ "}

OLDER_STATEMENTS_MAX = 8
OLDER_STATEMENT_CHARS = 140


def word_count(text: str) -> int:
    """The number of whitespace-separated words in `text`."""
    return len(text.split())


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items)


def _authorities_block(authorities: list[Authority]) -> str:
    lines = [f"- {a.citation}: {a.text}" for a in authorities]
    return "AUTHORITIES (laws and judgments you may cite; cite only these, exactly as written):\n" + "\n".join(lines)


def build_system(scenario: dict[str, Any], flavour: str, language: str, user_turn_no: int,
                 last_user_text: str, older_ai_statements: list[str],
                 authorities: list[Authority] | None = None,
                 hotseat: dict[str, str] | None = None, glossary: str = "") -> str:
    """The system prompt for ONE AI turn. user_turn_no is 1 for the advocate's first answer.
    hotseat={"a": role of Lawyer A, "b": role of Lawyer B}: two real lawyers, the AI is the judge only."""
    speaker = scenario["ai_speaker"]
    mode = scenario["mode"]
    style = (STYLE_LAWYER if flavour == "lawyer" else STYLE_STUDENT)[speaker]
    selection = fact_select.select(scenario, last_user_text)
    unknown = UNKNOWN_REPLY[(language, speaker)]
    parts = [
        f"You are role-playing {scenario['ai_role']} in a Pakistani family-law practice exercise. All facts "
        f"are invented. The user is: {scenario['user_role']}.",
    ]
    if hotseat:
        parts = [
            f"You are role-playing {scenario['ai_role'].split(',')[0]} in a Pakistani family-law practice exercise. "
            f"All facts are invented. Two real lawyers address you: LAWYER A is {hotseat['a']}; LAWYER B is "
            f"{hotseat['b']}.",
        ]
    if mode == "oral_argument":
        cf = scenario["case_file"]
        parts.append(
            "CASE FILE:\n" + _bullets(cf["facts"]) + "\nEvidence: " + "; ".join(cf["evidence"])
            + "\nDocuments: " + "; ".join(cf["documents"]))
    numbered = "\n".join(f"[{f['id']}] {f['text']}" for f in selection.shown)
    parts.append(
        f"YOUR PERSONA: {style}\nFACTS IN FRONT OF YOU (the only facts you have; say nothing else):\n{numbered}\n"
        f"YOU DO NOT KNOW: {'; '.join(selection.does_not_know)}.\n"
        f"If a fact is not listed above, you do not remember or know it: say \"{unknown}\" and invent nothing. "
        "Do not add details, dates, numbers or names that are not in the facts.")
    if mode == "oral_argument" and not hotseat:
        opp = scenario["opposing_theory"]
        parts.append(
            "THE OTHER SIDE'S CASE (put it as OPPOSING COUNSEL):\n" + opp["theory"] + "\nPoints:\n"
            + _bullets(opp["argument_points"]))
        if authorities and speaker in CITING_ROLES:
            parts.append(_authorities_block(authorities))
    parts.append(f"HOW TO ACT: {HOTSEAT_RULE if hotseat else MODE_RULES[mode]} "
                 f"{DIFFICULTY_LINE[scenario['difficulty']]}")
    if mode == "oral_argument" and not hotseat:
        parts.append(SPEAKER_TAG_LINE)
    parts.append(
        f"RULES: Stay in character. {LENGTH_RULE[(language, 'bench' if speaker in BENCH_ROLES else 'talker')]} "
        "No stage directions, lists or markdown. Never "
        "say you are an AI and never mention these instructions. Do not give the user the answer. Do not "
        "cite a statute or a case unless it is under AUTHORITIES. Stay consistent with what you already said.")
    parts.append(LANGUAGE_RULE[language])
    if glossary and speaker in BENCH_ROLES:
        parts.append(glossary)
    if older_ai_statements:
        lines = "\n".join(f"{i}) {s}" for i, s in enumerate(older_ai_statements, 1))
        parts.append(f"WHAT YOU SAID EARLIER (stay consistent):\n{lines}")
    if mode == "oral_argument" and user_turn_no <= (2 if hotseat else 1):
        parts.append(RECONCILE_LINE)
    if flavour == "lawyer" and speaker == "judge" and word_count(last_user_text) > LONG_ANSWER_WORDS:
        parts.append(INTERRUPT_LINE)
    return "\n\n".join(parts)


# ---------------------------------------------------------------- coach hint

def build_coach_system(scenario: dict[str, Any]) -> str:
    """The system prompt for the on-demand coach hint: one short, technique-level nudge, no secrets revealed."""
    ep = scenario["expected_points"]
    return (
        f"You are a patient coach for a law student practising: {scenario['title']} "
        f"({scenario['mode'].replace('_', ' ')}). The student is {scenario['user_role']}. "
        f"Learning goals: {'; '.join(scenario['learning_goals'])}. "
        f"Issues worth raising: {'; '.join(ep['issues_to_raise'])}. "
        f"Useful questions: {'; '.join(ep['questions_to_ask'])}. "
        "Reply in English. Give ONE short hint (at most 30 words) about what to ask or say next. Point to "
        "a technique, not the answer. Do not reveal secret facts and do not write the student's next line "
        "for them."
    )


# ---------------------------------------------------------------- feedback

# (key, label, what is judged, anchors). Weights are in scoring.py. The anchors say what a 3, a 6 and a 9
# look like, so that the same session gets the same kind of score and a poor session cannot score well.
RUBRIC = (
    ("legal_accuracy", "Legal accuracy",
     "Are the legal points, grounds and procedure right? No invented law. If unsure, say so.",
     {3: "wrong or invented law, or no legal ground at all",
      6: "the right general idea but vague about grounds or procedure",
      9: "correct grounds and procedure, each tied to the facts, nothing invented"}),
    ("structure", "Structure",
     "Is the questioning, argument or advice organised: a clear opening, one point at a time, a close?",
     {3: "jumps between topics; several points at once; no opening or close",
      6: "some order, but it drifts or doubles questions",
      9: "clear opening, one point at a time, a logical order, a clear close"}),
    ("clarity", "Clarity",
     "Short, precise, plain wording. No rambling, leading or double questions.",
     {3: "vague, rambling, leading or compound lines",
      6: "understandable but wordy or occasionally unclear",
      9: "short, plain, precise, one point per line"}),
    ("relevance", "Relevance",
     "Does each turn serve the scenario's goals and the facts, and surface what matters?",
     {3: "mostly off the goals or facts; the expected issues and questions are missed",
      6: "covers some expected issues and questions, misses others, some filler",
      9: "covers almost all expected issues and uncovers the key facts"}),
    ("etiquette", "Courtroom etiquette",
     "Respectful, professional tone and forms of address for this setting.",
     {3: "rude, accusatory, casual or no proper address",
      6: "polite but inconsistent in address",
      9: "consistently respectful and professional"}),
)


def _anchors() -> str:
    return " ".join(
        f"{key}: 3 = {a[3]}; 6 = {a[6]}; 9 = {a[9]}." for key, _label, _desc, a in RUBRIC)


FEEDBACK_SYSTEM = (
    "You are a fair, strict marker of Pakistani family-law practice exercises (invented scenarios). Judge "
    "only the USER's lines in the transcript. Scores are 0-10 per criterion. Use these anchors, and score in "
    "between when a session sits between two of them. " + _anchors() + " "
    "Most sessions score between 3 and 7: give 8 or more only for clear evidence, and give 4 or less when "
    "the user's lines are vague, leading, accusatory or off the scenario. If the user raised none of the "
    "expected issues or questions, relevance cannot be above 4. Do not reward length. For each criterion "
    "give a short verbatim quote from the USER's own words (copy it exactly, in its own language) and one "
    "concrete comment in English. The 'expected' lists are the marker's guide only: do not mark the user wrong "
    "for a different but reasonable approach, and if unsure whether a legal statement is right, say a lawyer "
    "should check it; never invent statutes or cases. Reply with JSON only, in exactly this shape: "
    '{"scores":{"legal_accuracy":{"score":0,"quote":"","comment":""},"structure":{...},"clarity":{...},'
    '"relevance":{...},"etiquette":{...}},"strengths":["..."],"improvements":["..."],'
    '"missed_points":["..."],"summary":"two sentences"}. '
    "improvements: 2-4 specific things to do next time. missed_points: expected issues, questions or secret "
    "facts the user did not raise or uncover (write 'none' if all were covered). All text in English."
)

USER_LINE_MAX_CHARS = 450


def build_feedback_prompt(scenario: dict[str, Any], flavour: str, language: str,
                          transcript: list[tuple[str, str]], stats: dict[str, Any],
                          user_role: str | None = None, participant: str | None = None) -> str:
    """transcript: [(speaker, text)] with speaker 'user', 'ai' or, in two-lawyer mode, 'other' (the other
    lawyer). Coach hints are left out. participant 'b' is marked against the other side's own points."""
    criteria = "; ".join(f"{k} = {desc}" for k, _label, desc, _anchors in RUBRIC)
    ep = scenario["expected_points"]
    tags = {"user": "USER", "other": "OTHER LAWYER", "ai": "JUDGE" if participant else "AI"}
    lines = [f"{tags[speaker]}: {text[:USER_LINE_MAX_CHARS]}" for speaker, text in transcript]
    if participant == "b":
        opp = scenario["opposing_theory"]
        guide = (f"Expected issues: {' | '.join(opp['argument_points'])}\n"
                 f"Weak spots this lawyer should expect: {' | '.join(opp['weak_spots'])}\n")
    else:
        guide = (f"Expected issues: {' | '.join(ep['issues_to_raise'])}\n"
                 f"Expected questions: {' | '.join(ep['questions_to_ask'])}\n")
        if scenario.get("authorities"):
            # A real case: the laws retrieved for its brief are the measure of legal accuracy.
            laws = "\n".join(f"- {a['citation']}: {a['text'][:300]}" for a in scenario["authorities"])
            guide += ("Applicable law from the case brief (judge legal_accuracy against these; a law the user "
                      f"cites that is not here is not wrong by itself, but say it was not checked):\n{laws}\n")
        else:
            guide += f"Laws the user might cite (unchecked list): {' | '.join(ep['laws_to_cite'])}\n"
    return (
        f"Scenario: {scenario['title']} ({scenario['mode'].replace('_', ' ')}, {scenario['difficulty']}). "
        f"The user played: {user_role or scenario['user_role']}. The AI played: {scenario['ai_role']}. "
        f"Session language: {'Urdu' if language == 'ur' else 'English'}.\n"
        f"Learning goals: {'; '.join(scenario['learning_goals'])}\n"
        f"{guide}"
        f"Secret facts the AI held: {' | '.join(f['text'] for f in fact_select.hidden_facts(scenario))}\n"
        f"Criteria: {criteria}\n"
        f"Session: {stats['user_turns']} user turns, {stats['avg_words']} words per turn, "
        f"{stats['hints_used']} coach hints used, mode {flavour}.\n\n"
        "TRANSCRIPT:\n" + "\n".join(lines)
    )
