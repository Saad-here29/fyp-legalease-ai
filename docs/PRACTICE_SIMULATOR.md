# Practice Simulator

A prototype for FR-PS-01..04: role-play practice for law students and lawyers, **family law only**, in English or Urdu.
Everything in it is **mock data, to be reviewed by a lawyer**. The language model is Groq's `openai/gpt-oss-120b`
(pre-trained; the team did not train it). It does not look up the law yet.

## What it does

| Requirement | What exists |
|---|---|
| FR-PS-01, scenarios | 12 invented family-law scenarios in `backend/app/simulator/data/scenarios.json`: khula and dissolution (3), maintenance (2), custody and guardianship (2), dower and dowry (2), talaq (1), second marriage (1), inheritance (1). Modes: client interview (5), cross-examination (3), oral argument before a family-court judge (4). |
| FR-PS-02, dialogue | A turn-by-turn conversation with the AI as client, witness, or judge (who also speaks for the other side's counsel). Stays in character, 1 to 3 short sentences per turn. |
| FR-PS-03, feedback | One model call at the end scores five criteria on a fixed rubric, quotes the user's own words and says what to improve. |
| FR-PS-04, progress | `GET /api/v1/students/{id}/progress` (and `/simulator/progress`): sessions, averages, a trend chart, weakest criterion. |

Student mode: a patient AI and a coach-hint button (5 per session). Lawyer mode: a hostile witness, a judge who
interrupts long answers, and a time limit; no hints. The mode follows the account's role.

## Files

```
backend/app/simulator/
  data/scenarios.json   the 12 scenarios (mock data)
  catalogue.py          loads and validates them; decides what the user may see
  prompts.py            persona, coach and feedback prompts
  facts.py              which facts the model may see on this turn (local, no model call)
  grounding.py          >>> the place where laws will be retrieved later (empty today) <<<
  scoring.py            rubric maths, quote check, progress
  service.py            sessions, turns, hints, feedback, progress
  db.py, models.py      the simulator's own SQLite database (sim_sessions, sim_turns)
  errors.py             "busy, try again" and the other friendly errors
backend/app/api/v1/simulator.py     the routes
backend/app/tests/unit/test_simulator.py     74 tests, the model is always a fake
frontend/src/features/practice-simulator/    library, session, report, progress, speech.js, urdu.css
frontend/src/features/practice-simulator/courtroom/   the scene: Avatars.jsx (SVG people), CourtroomScene.jsx, seats.js, gavel.js, courtroom.css
scripts/simulator/seed_demo.py      demo users and databases without PostgreSQL
scripts/simulator/live_smoke.py     live check with a token budget
scripts/simulator/fake_ai_server.py a CANNED-AI backend (port 8011) for testing the screens with no model
```

### A scenario, built for a later grounded version

| Block | Holds | Used for |
|---|---|---|
| `case_file` | `facts`, `evidence`, `documents`. `user_sees` says which parts the user sees (in an interview only the intake note). | the judge's file; shown in full in the report |
| `fact_sheet` | numbered `facts`, each `public` or `hidden`; each hidden fact has `triggers` (English and Urdu words or phrases); and a `does_not_know` list. The model sees only the facts selected for the turn (below). If a fact is not in front of it, it says "I don't remember" (judge: "That is not in the file before me"; Urdu: "مجھے یاد نہیں"). | the AI's persona |
| `opposing_theory` | the other side's theory, `argument_points`, `weak_spots` | put by the judge as OPPOSING COUNSEL (oral argument only) |
| `expected_points` | `issues_to_raise`, `questions_to_ask`, `laws_to_cite` | the marker's guide; shown to the user only after the session |
| `retrieval_hints` | search phrases for the knowledge base | **unused today** |

The fact sheet, opposing theory and expected points never leave the server while a session runs (a test checks
that no hidden fact, argument point or expected question appears in `GET /simulator/scenarios`).

**What the model is shown (`facts.select`).** The model is never given the whole fact sheet. Each turn the server
picks, locally and with no model call, all the public facts plus **at most two** hidden facts whose triggers match the
user's latest message (most matching triggers first; English triggers match at the start of a word, so `visit` also
matches `visited`; Urdu triggers match anywhere, after Arabic letter variants are made equal). Every other hidden fact
stays on the server, so it cannot leak. The prompt also lists what the character does not know. A fact that was shown
on one turn is not shown on the next unless the new message triggers it again; consistency over turns comes from the
"what you said earlier" note.

## The flow of one turn, function by function

1. `SessionPage.submit` (frontend) takes the text from the box and calls `simulatorApi.sendTurn`, which posts to
   `POST /api/v1/simulator/sessions/{id}/turns`.
2. `api/v1/simulator.py: send_turn` runs `_sim_user`, which signs the user in and **closes the main-database session**
   (no transaction may stay open across a model call), then calls `SimulatorService.send_turn`.
3. `_owned_session`: the session is yours and active. `_seconds_left`: the lawyer-mode time limit. The turn cap
   (`SIMULATOR_MAX_USER_TURNS`, 30) is checked.
4. `_clean_input`: not empty, at most 1,500 characters.
5. `_turns` and `_chat_messages`: the history as model messages. Coach hints are left out.
6. `_older_ai_statements`: what the AI said earlier that fell outside the 8-message window (up to 8 lines, 140
   characters each), so it stays consistent over 10+ turns.
7. `grounding.authorities_for`: **the knowledge-base hook. It returns an empty list today.**
8. `prompts.build_system` calls `facts.select` with the user's message and builds the prompt from: role, case file (judge
   only), **the selected numbered facts and the does-not-know list**, the other side's case (judge only), how to act,
   the language rule, earlier statements, and two rules driven by the turn, never by what the user wrote: on the
   **first exchange** the judge must try for reconciliation, and in lawyer mode a judge **interrupts** an answer of
   more than 45 words.
9. `_ask` makes the one model call through the existing `AIClient.chat` (`reasoning_effort="low"`, 450 token cap). A
   429 or any provider failure becomes `SimulatorBusy` (503, "The simulator is busy right now. Wait about a minute and
   send your answer again. Nothing you said was lost.").
10. `split_turns` (oral argument): the reply starts with `JUDGE:` or `OPPOSING COUNSEL:`, and the tag becomes the turn's
    `persona`. **A tag in the middle of a reply splits it**: one turn per speaker, each with its own persona, its own
    bubble and its own voice. `cap_reply` then removes markdown, stage directions and labels and limits each turn:
    client and witness 3 sentences / 70 words (Urdu 2 / 40); **judge and opposing counsel 2 sentences / 45 words** (the
    prompt asks for at most 2 short sentences and one question). A reply is **only cut at a sentence end**: a sentence
    cut off by the token limit is dropped, and a first sentence longer than the word limit is kept whole. The Urdu full
    stop `۔` and question mark `؟` count as sentence ends.
11. `_add_turn` once for the user and once per speaker, and one commit. **Nothing is saved when the call fails**, so a retry never duplicates.
12. Back in the browser: `append` adds the user turn and every AI turn (`ai_turns`) to the transcript, and `say` speaks
    them in order with `speech.speak`, each in the voice for its own persona.

Coach hint: `hint` (student mode only) makes one small call with the last six lines and the expected points, and
returns at most 30 words in English.

Feedback: `end_session`, then `report`, then `_generate_feedback`: `prompts.build_feedback_prompt` (transcript,
expected points, secret facts, stats), one `AIClient.complete_json` call, `scoring.parse_json`, `scoring.normalise`,
and the result is stored. Reading the report again makes no new call. If the service was busy, the session is already
ended and `GET .../report` tries again.

## The rubric

Five criteria, each scored 0 to 10 by the model:

| Criterion | Weight | Judges |
|---|---:|---|
| Legal accuracy | 30% | legal points, grounds, procedure; no invented law |
| Structure | 20% | organised questioning, argument or advice |
| Clarity | 20% | short, precise, plain wording |
| Relevance | 15% | serves the scenario's goals and facts |
| Courtroom etiquette | 15% | tone and forms of address |

The code, not the model, decides what is kept (`scoring.normalise`): scores are clamped to 0..10; the **overall
(0 to 100) is computed here** from the weights (a missing criterion is left out and the weights re-spread); a quote
that is not in the user's own words is dropped and never shown as theirs (`quote_verified`); lists are trimmed. Bands:
80+ Strong, 60+ Good, 40+ Developing, below that Needs work. Sessions under 3 answers are flagged as less reliable.
**Anchors.** The marker is given what a 3, a 6 and a 9 look like for each criterion (for example clarity: 3 = vague,
rambling, leading or compound lines; 6 = understandable but wordy; 9 = short, plain, one point per line), is told that
most sessions fall between 3 and 7, that vague, leading, accusatory or off-topic lines score 4 or less, and that
relevance cannot be above 4 if none of the expected issues or questions were raised. The anchors are in
`prompts.RUBRIC` and a test checks every criterion has all three.

The `laws_to_cite` list is **unchecked**: the marker is told not to mark a different reasonable approach wrong.
The report says on every view that the scores are AI-generated, a learning aid, not an assessment and not legal advice.

## Urdu mode

Chosen per session (library toggle) and switchable during one. **Implemented:** the opening line is in Urdu; the
model is told to reply in simple spoken Pakistani Urdu in Urdu script, 1 or 2 short sentences, keeping terms such as
FIR and affidavit in English; Urdu text is right to left in Noto Nastaliq Urdu, **bundled locally** (npm
`@fontsource/noto-nastaliq-urdu`, SIL OFL 1.1, served from our own build); English words inside an Urdu line fall back
to IBM Plex Sans. Feedback and coach hints are in English (the user's own Urdu words are quoted).

**Checked in a real browser (headless Chrome):** the Urdu line renders right to left, the computed font is Noto
Nastaliq Urdu, the font files load from our own host, the Urdu typed box is right to left, a failed send keeps the
typed text, and the "no Urdu voice" notice shows when the browser has no Urdu voice.

**Not tested, so not claimed:** Urdu speech recognition (`ur-PK`) and an Urdu voice. The test browser has no
microphone and no voices. Whether a given browser recognises Urdu or has an Urdu voice depends on the browser and the
operating system. The quality of the model's Urdu, and every Urdu opening line in the scenarios, have not been reviewed
by a native speaker or a lawyer.

## Voice

Browser Web Speech API only. **Recognition:** push-to-talk (hold the big button or Space), language `en-US` or `ur-PK`.
What it hears goes into an **editable box**; nothing is sent until the user presses Send. **Speaking:** a different
voice and pitch for judge, witness, client and counsel. If there is no Urdu voice, Urdu replies are shown as text only
and the page says so; Urdu text is never read in an English voice. No microphone, no permission, no network or an
unsupported browser (for example Firefox) gives a plain message and the typed box keeps working.

## The courtroom screen

The session screen is a scene (`courtroom/CourtroomScene.jsx`): the judge on a raised bench at the top centre with the
court reader beside it; **your counsel table with your client on the left**; **the opposing counsel table on the
right**; the **witness box** in the centre. Below it: the live transcript, the big push-to-talk button, the editable box
(what the microphone hears is put there, and nothing is sent until Send), an **Objection** button, an **exhibits**
panel, and a clock (a countdown in lawyer mode, elapsed time in student mode). The people are original flat SVG
illustrations (`Avatars.jsx`), not real or known characters; whether the judge, witness or opposing counsel is drawn
as a woman or a man comes from the scenario data (`ai_gender`, `opposing_gender`).

- **Who is speaking.** Each AI turn already carries a speaker tag (`persona`: judge, counsel, witness, client). The scene
  maps it to a seat (`seats.js: seatForPersona`), lights that seat with a ring, a **sound wave** and a moving mouth, and
  shows the words as a **subtitle** (right to left in Nastaliq for Urdu). A reply with two speakers is shown one after the
  other, each lit in turn. Your own lines light your seat while you speak (the interim words while the microphone
  listens) and when you send.
- **The court reader** is a scripted announcer, not the AI: it opens the court ("All rise. The court is in session: ...")
  and announces when time is up. Its lines are not part of the transcript and cost no tokens; the plate says "scripted".
- **Gavel.** A subtle gavel sound (made with the Web Audio API, no audio file, low volume) and a small tap of the gavel
  on the bench when the court opens and when the judge gives an order or a ruling (a plain question does not ring it).
  An order is recognised by words such as order, direct, produce, submit, proceed, adjourn, granted, dismissed,
  sustained, overruled (and Urdu equivalents). "Gavel on/off" turns it off.
- **Thinking.** While a reply is loading, three bouncing dots and a slight bob appear on the seat that will answer.
- **Objection.** Available in hearing scenarios (disabled with a tooltip elsewhere). It puts "Objection, My Lady." in the
  box for you to add the ground; the judge is told to rule at once, sustained or overruled, with a one-line reason.
- **Exhibits.** The documents and then the evidence in the case file, lettered A, B, C. In a client interview there are
  none yet (the client has not shown you her papers).
- **Laptop, projector, full screen.** The scene is sized in container units, so it scales. On a short screen (under
  820 px high) the figures shrink so the controls stay near. **Projector view** enlarges the whole page by 20%, and
  **Full screen** shows the scene alone. Animations stop under the system's "reduce motion" setting.

## Client interviews are held in chambers

A client interview is not a hearing, so the screen is not a courtroom. The scene is a small office: **you and the client at
one desk**, a window and a shelf. There is no judge's bench, no court reader, no opposing counsel, no witness box and no
gavel. The opening line is scripted and labelled "Chambers": "Interview in chambers. Your client is waiting." (Urdu:
"چیمبر میں ملاقات۔ آپ کا موکل انتظار کر رہا ہے۔"); there is no "All rise". The name of the room sits in a strip above the
picture with the clock, not on top of it, so a label can never overlap the bench or a seat (checked at 900, 1366 and 1920
px for both rooms).

## Urdu full stop

Urdu sentences end with U+06D4 (ARABIC FULL STOP). Noto Nastaliq Urdu draws that mark as a long horizontal stroke, which looks like
a hyphen but is not one. Our code adds nothing: every quoted Urdu string in the code and data was checked (22 end with U+06D4, 5 with the Urdu
question mark, the rest with letters or other marks such as ! and ], none with a hyphen or tatweel), and in the browser the last character of
the client's Urdu opening line was U+06D4 with no ASCII hyphen in the text, in the font Noto Nastaliq Urdu (its own glyph for that
mark is 26.5 px wide against 8.3 px in a generic font). `docs/demo_screenshots/16_urdu_full_stop_zoom.png` shows it.

## Two lawyers, one laptop (hot-seat)

On any hearing scenario, the library offers "Two lawyers, one laptop". Two real people share the laptop: **Lawyer A**
argues the scenario's own side and **Lawyer B** the other side (`opposing_role`). Each has their own push-to-talk button,
editable box, Send and Objection. One AI judge answers both: each line it receives starts with `[Lawyer A]` or
`[Lawyer B]`, and it is told to be the judge only, to address the lawyer who just spoke, to be even-handed, and to rule on
objections. The AI never speaks as counsel in this mode (the other side's script is not even in its prompt). Only one
microphone listens at a time.

**Feedback and scores are kept per participant**: ending the session makes one feedback call for each lawyer, judging only
that lawyer's own lines (the other lawyer's lines are shown as context), with Lawyer B marked against the other side's own
points. A lawyer who never spoke is not marked, and a retry after a busy service redoes only the lawyer that is missing.
Two-lawyer sessions are **not** added to the account's progress, because two people share one account. There is no coach in
this mode. The library also shows a clearly labelled **"Coming next: play with a partner on another device"** card; it is
not built and does nothing. There is no remote multiplayer.

## The place for laws and judgments (not connected)

`backend/app/simulator/grounding.py: authorities_for` is the marked place. A later version will take a scenario's
`retrieval_hints` and the advocate's last answer, search the knowledge base (`app/kb`, and the judgments index), and
return `Authority(kind, citation, text)` items. `prompts.build_system` already puts them under "AUTHORITIES" for the
**judge and the opposing counsel only** (never a witness or client) and tells them to cite only those; a test covers
this with a fake. Then `app/ai/citation_check` should check the reply, as the chat does. Until then no law is cited and
no index is needed.

## Limits

- Groq's free tier: 8,000 tokens a minute and 200,000 a day, shared with the whole app. A turn sends the persona (about
  500 tokens), at most 8 history messages and the earlier-statements note. Busy means a friendly "try again".
- The AI plays from a short file. It can still drift or contradict itself; the earlier-statements note only reduces it.
  Coherence over 10+ turns is tested with a fake model for the mechanics (window size, earlier statements carried);
  it has **not** been judged with the real model over 10 turns.
- The judge speaking for the other side is one model playing two roles, tagged per turn.
- One user at a time per session; no multi-party hearings; no uploading documents; no audio is stored.
- Scenarios are invented and unreviewed. Statute names are limited to Acts the team believes exist. Do not present any
  as advice.
- Feedback language is English even for an Urdu session.

## Run it

Needs `backend/.env` (made from `.env.example`). Without PostgreSQL the demo uses two local SQLite files: the app's
own (users only) and the simulator's (`sim_sessions`, `sim_turns`). The setup done on this machine:

```powershell
cd backend
venv\Scripts\python ..\scripts\simulator\seed_demo.py          # creates both databases and two demo users
# put your GROQ_API_KEY in backend\.env, then (ports 8000/5173 were busy on this machine, so 8010/5183):
$env:CORS_ORIGINS="http://127.0.0.1:5183"; venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8010
cd ..\frontend
$env:VITE_API_BASE_URL="http://127.0.0.1:8010/api/v1"; npm run dev -- --host 127.0.0.1 --port 5183
```

Open http://127.0.0.1:5183/login. Demo users: `demo.student@example.com` (student mode) and
`demo.lawyer@example.com` (lawyer mode), password `Demo@12345`. With a real PostgreSQL `DATABASE_URL`, sign in with a
real student or lawyer account; `seed_demo.py` refuses to touch PostgreSQL. **`scripts/start_demo.ps1` stops whatever
listens on ports 8000 and 5173**, so do not use it if another project runs there.

## Tests

`pytest app/tests/unit/test_simulator.py`: 84 tests, no model calls (the model is a fake, and a guard fails any test
that reaches the real client). They cover the catalogue (12 scenarios, family topics only, structure, secrets hidden,
reconciliation opening in both languages), access (clients refused, sessions private), the turn flow (saved together,
nothing saved on failure, 12-turn window and consistency note, time limit, interruption rule, first-exchange
reconciliation, `JUDGE` and `OPPOSING COUNSEL` tags and splitting of an inner tag, fact selection: a hidden fact is absent from the
prompt until its trigger appears, at most two are shown, English prefix and Urdu triggers, and **every scenario is
checked with neutral questions to confirm no hidden fact is shown**, judge length and sentence-end cuts), coach hints, feedback (stored, quote check,
retry after busy or unreadable), progress, the rubric maths, Urdu (session language, switching, 2-sentence cap with
`۔`, English feedback, Urdu quote check) and the grounding hook. The frontend passes `npm run lint` and `npm run build`.

## Measured

| What | Result |
|---|---|
| Backend tests | 84 passed |
| Real-browser UI check (headless Chrome, no model) | library 12 scenarios; topic filter and mode filter work; Urdu session renders right to left in Nastaliq; typed answer in Urdu kept after a failed send; English/Urdu switch works; progress empty state |
| Voice | not testable in the headless browser (0 voices, no microphone) |
| First live run (10 witness turns, 3 Urdu turns, 4 judge turns, 4 client turns, 1 feedback) | found: the client gave away several hidden facts to an open question, the witness invented a school report, one judge reply held two speakers, judge replies were long. English turn about 575 tokens on average (484 to 651 as the history grows); Urdu turn 584 on average (3 turns), about 16% more than an English turn at the same turn number (552/563/638 against 484/491/536); feedback 1,509 tokens |
| Second live run, after the fixes (one token meter, hard cap 8,000, **7,807 used**) | below |

**Second live run (`scripts/simulator/live_smoke.py`; the full output was shown in the session and is saved in `live_run2.json` outside the repo):**

| Check | Result |
|---|---|
| Feedback calibration: a deliberately poor 5-turn session (vague, leading, off the point) | **30.0** ("Needs work"; all five criteria scored 3) |
| The same for a good 5-turn session (closed, single-fact questions) | **84.0** ("Strong"; scores 9, 6, 9, 9, 9) |
| Client: first answer to "tell me in your own words what happened" | the server showed the model only public facts 1 to 3; the reply used only those (2 sentences) and revealed no hidden fact |
| Witness, 5 turns | replies of 3 to 9 words; "where did you stay" and "have you seen his school report" were answered "I don't remember" (before the fix the witness invented a school report); a hidden fact appeared only on the turn whose question triggered it |
| Judge, 2 turns (the third was stopped by the token guard) | 1 sentence (22 words) and 2 sentences (27 words); no reply passed 2 sentences |
| Tokens per turn | client first answer 512; witness 464, 487, 509, 525, 566; judge 763 and 780; each feedback call 1,545 and 1,656 |

What this does **not** show: the poor and good sessions were scored once each, so there is no measure of how much a
score varies between runs; their AI lines were canned (only the feedback call was real); the good session's 9 for
legal accuracy is generous for a cross-examination with no legal claim in it. The split of an inner speaker tag was
verified by tests with a fake model, not live (the third judge turn, where the other side's counsel usually speaks, was
not run). The 10+ turn run was not repeated, and no judge or client session was run for 10 turns.

**Final live round (real model, one meter over every call, hard cap 8,000, 7,368 used; `scripts/simulator/live_final.py`).** The three
checks asked for need about 20,000 tokens, so they could not all run; the script ran them in this order and stopped before the cap:

| Check | What happened |
|---|---|
| (b) Two lawyers, 3 short turns each | The six turns were written to the database with canned judge lines (**no model call**); the two feedback calls, one per lawyer, were **real** (1,881 and 1,773 tokens). Lawyer A **72.5** ("Good"), Lawyer B **50.0** ("Developing"); each report counted 3 answers; all ten quotes were verified as that lawyer's own words. B's improvements were set against the other side's points. |
| (c) Urdu hearing, 4 turns and Urdu feedback | **2 of 4 turns** ran (894 and 921 tokens), then the budget left was kept for the feedback (1,899 tokens, scored **43.5**, written in English, all five quotes verified Urdu). Both judge replies were one sentence (32 and 27 words) and ended with ؟ and ۔. **Bug found:** turn 2 began "جج:" (the Urdu word for Judge and a colon), which the code did not remove. |
| (a) English hearing, 10 turns with opposing counsel | **Not run.** Ten hearing turns need about 8,000 tokens by themselves. Opposing counsel therefore did not speak in this round (it did in the first live run, and in tests with a fake model). |

**Fix for the bug (not re-run live, the budget was spent):** a short Urdu label at the start of a reply is now removed like "Judge:" is,
and Urdu speaker tags (جج, جسٹس, منصف for the judge; مخالف وکیل, وکیل مخالف, وکیل for counsel) split a reply into separate
bubbles like the English ones. Tests use the exact reply that failed. Tokens per call: 1,881 / 1,773 / 894 / 921 / 1,899.

**Courtroom scene and two-lawyer mode (screenshots in `docs/demo_screenshots/`, see its README).** Chrome, headless, against
a canned-AI backend for most of it:

| Check | What I saw |
|---|---|
| Library | 12 scenarios; 4 hearings with a "Two lawyers, one laptop" button; the "Coming next" card |
| Opening | the court reader lit and subtitled, the gavel tapped, then the judge lit with the reconciliation question |
| Laptop 1366x768 | scene 1030 x 376 px, no horizontal scroll; no overlapping name plates after a fix |
| Thinking | with the reply held back 1.6 s, the dots appeared on the judge's seat |
| Two speakers in one reply | the seats lit in turn (judge, then opposing counsel) and the transcript held two separate bubbles |
| Objection | the box began "Objection, My Lady. "; the canned judge's "Sustained" tapped the gavel |
| Urdu | subtitle, bubbles and box right to left in Noto Nastaliq Urdu; the no-Urdu-voice notice showed |
| Projector 1920x1080 | scene 1568 px wide, no horizontal scroll; Full screen entered (`document.fullscreenElement` was the scene) |
| Witness / interview | the witness lit in the box; in the interview the exhibits panel said there are none yet; Objection disabled outside a hearing |
| Hot-seat | two push-to-talk buttons and two boxes; A's turn lit the left table, B's the right; the judge answered both; "LAWYER A / LAWYER B" labels; the report had two sections (canned scores 72 and 48) |
| Real model (Groq), 3 calls | the judge answered a reconciliation reply and ruled on an objection ("Objection overruled; the remarriage may affect the child's home environment, which is relevant to welfare."), the gavel tapped on "overruled", and the witness answered in one line. **2,052 of a 3,000-token cap** (786, 802 and 464) |

Not verified: the gavel *sound* was started (the audio calls succeeded) but nobody listened to it, so its loudness and
quality are untested; the sound-wave and mouth animations were seen to switch on (classes and screenshots), not judged for
smoothness; a real microphone and a real voice were not available (see Voice), so the push-to-talk buttons were only checked
to exist and be enabled; the hot-seat feedback was exercised with canned feedback, never with the real model; the
scene was not looked at on a real projector.

## Courtroom hearings (the main path)

Every demo scenario is now a **full courtroom rehearsal**, not an interview. The user is the advocate and already has
the facts. Code: `app/simulator/hearing.py`, data in `app/simulator/data/hearings.json` (three invented cases, each
with two sides). The older interview and drill scenarios still exist but are collapsed under "Earlier drills and
interviews" and are not part of the demo path.

- **Cast.** Judge and court reader on the bench; my counsel table with **my client** (silent); the opposing counsel's
  table with the **opposing party**; the **witness box**. The AI plays judge, opposing counsel, opposing party and
  witnesses, each with its own persona, name plate, avatar gender and server voice. The court reader is scripted.
  If the user acts for the other party the sides swap (side a / side b).
- **Hidden facts exist only for witnesses and the opposing party.** The user's own client has none: the user knows
  the whole account (it is the **case brief**: what my client told me, the documents, my goals). The server shows the
  model only the public facts plus at most two hidden facts that the user's last question touches (`facts.py`).
- **Stages** (`StageBar`): case called, opposing side opens, my response, witnesses, final arguments, judge's order.
  *Called* and *opposing opens* are scripted (reader, the opposing counsel's opening from the data file, the judge's
  invitation) and cost no model call. Witness examination is cross-examination for the other side's witnesses and
  examination-in-chief for my own. The judge's order is one model call, at most 3 sentences. Moving on is forward only.
- **Judge strictness** (setup): gentle, standard, strict (default: gentle for students, strict for lawyers).
- **My cases** (Practice home): three **mock** cases with an invented "Hearing in N days" and *Prepare for hearing*
  (setup: side, start stage and witness, strictness, language, voice input), then the case brief and *Begin the hearing*
  (that click also lets the browser play sound). `case_sources.py` marks where real data will plug in: cases from Case
  Management, documents from Document Analysis, laws and judgments from the knowledge base (the judge prompt already has
  an empty AUTHORITIES slot). The screen says "Mock data" and lists these three places as "not connected".
- **API.** `GET /simulator/cases`, `POST /simulator/hearings/sessions`, `POST /simulator/sessions/{id}/stage`; turns,
  hint, end and report are the same routes as before. New columns on `sim_sessions` (format, side, stage, strictness,
  witness_id) and `sim_turns` (character) are added in place by `_add_missing_columns`.

## Server voices (edge-tts)

`POST /simulator/tts` (`app/simulator/tts.py`) turns a line into an mp3 with **edge-tts 7.4.2**, which uses Microsoft's
online read-aloud voices (the server needs the internet; the text of the line, invented courtroom dialogue, is sent to
that service). Audio is cached on disk by voice and text. Voices were read from `edge_tts.list_voices()` on 2026-11-30:
English has a different voice per role and gender (judge Sonia/Ryan, reader Neerja/Prabhat, counsel Libby/Thomas,
witness Jenny/Guy, opposing party Aria/Andrew, client Ava/Brian). **Urdu has only four voices** (ur-PK Uzma and Asad,
ur-IN Gul and Salman), so Urdu roles are also told apart by pitch and speed, which is a weaker difference.
The service drops some requests at random, mostly Urdu (three failures in one run, a 24.5 s retry, and again while making
test clips): the server tries up to 3 times. The screen plays lines one after another, lights the speaking seat for the
length of the audio, and if the server voice fails it says so on screen and falls back to the browser's voice (or text).
Saved samples of every voice: `docs/demo_audio/` (made by `scripts/simulator/tts_samples.py`).

## Hold-to-talk (both speech paths)

Hold the button or Space, speak, let go. Interim words show while talking. On release the recogniser is aborted after
450 ms and the words go to the editable box (the old build waited for the browser's own end of speech, which took about a
minute). A **Done speaking** button, a 1.5 s silence stop after words (8 s with none) and a hard 30 s cap apply to the
browser path; the server path also stops at 30 s. Two paths, switched in the setup screen or the session header:
**Browser microphone** (Chrome ur-PK / en-US, the fallback) and **Server (Whisper)**.

## Urdu quality

- `glossary_ur.py`: 157 family-law terms (Urdu spelling, common misspellings, Roman Urdu forms, English). One list, three
  uses: the Whisper `prompt` (14 terms), `correct()` (rapidfuzz, threshold 88, never touches words under 3 letters, returns
  what it changed, shown on screen), and a LEGAL TERMS line in the judge and counsel prompts of Urdu sessions.
- **Roman Urdu** ("meri muwakkila khula chahti hai") is accepted; the prompt tells the model to understand it and answer in
  Urdu script (tried live once, below).
- `POST /simulator/transcribe` (`stt.py`): Whisper large-v3 on Groq, `language=ur`. **Groq's limits, as its pages say
  (read 2026-11-30; the pages disagree with each other, so treat them as indicative):** file size 25 MB free / 100 MB
  developer (the playground says 19.5 MB); formats flac, mp3, mp4, mpeg, mpga, m4a, ogg, opus, wav, webm; whisper-large-v3 on
  the free tier 20 requests a minute, 2,000 a day, 7,200 audio seconds an hour, 28,800 a day. Groq's page does not state a
  prompt-length cap (OpenAI documents 224 tokens), so the prompt is kept short. The server refuses files over 5 MB.
- `scripts/simulator/record_wer_set.html` records your 30 sentences (your voice plus Chrome's recognition at the same time);
  `scripts/simulator/wer.py FOLDER` prints word error rate for Chrome raw, Chrome + glossary fix, Whisper without the
  prompt, Whisper with it, and with the fix. **No real result exists yet: it needs your recordings.**

## Measured in this round (2026-11-30)

- Tests: 117 passing in `test_simulator.py` (a fake model; edge-tts and Whisper are mocked).
- Real browser (Chrome headless, canned model): My cases, setup, case brief, full cast, stage bar, witness and order flow;
  server audio played in order with the right seat lit (reader 7.3 s, judge 8.5 s of audio); hold-to-talk words in the box
  587 ms after release with a fake recogniser that never ends by itself; Done speaking 659 ms; 1.5 s silence stop (2.1 s
  counting the 450 ms settle); 30.6 s cap; the Whisper path with Chrome's fake microphone device (a beep) and a canned
  transcript, 30.2 s cap; the server-voice-down message. Screenshots 18-25 in `docs/demo_screenshots/`.
- Real model, `scripts/simulator/live_hearing.py`: English witness turns 470 and 495 tokens; a judge turn with opposing
  counsel and party 1,134; the judge's order 714; Urdu judge turns 1,400 and 1,416 (one with Roman Urdu input, answered in
  Urdu script). First run 5,629 tokens, plus about 2,700 for two debugging runs.
- **Found by the live run and fixed:** one judge turn glued sentences together with no space ("care.The father") and had
  the other side say the user's own facts. Fixes: a general run-on splitter in `cap_reply`, and a clearer "user's own side"
  block in the judge prompt. A second live run of the same situation gave one clean speaker (one run is not proof).
- Real Whisper on 2 clips of **synthetic** (edge-tts) Urdu speech through `wer.py`: mean WER 0.20 for all three Whisper
  variants. Two synthetic clips only show that the script works; they are not a result.

## NOT tested (could not be, here)

A real microphone; how the voices *sound* (only that files were made and played in a headless browser; sizes are in
`docs/demo_audio/`); the audible gavel; real Chrome ur-PK recognition quality; real Whisper on a human voice; the word error
rate of either path (needs your recordings); the Urdu quality of the judge's replies (not reviewed by a native speaker or a
lawyer); the khula and maintenance cases with the real model (only the custody case was run live).

## Older demo script (the first prototype's interview path; DEMO_CHEATSHEET.md has the current one)

The earlier plan had a bail argument; bail is criminal law, so with the family-law scope it was replaced by a
family-court hearing. Sign in as the **student**, Chrome or Edge, English.

1. **Witness cross-examination, about 2 min** (Maintenance, "Cross-examining the employer in a maintenance case").
   Say: the AI is the husband's employer and answers only from its file. Ask: "When did you write the certificate and
   who asked for it?" then "Do salesmen receive commission?" then "Is commission shown on the slip?" Show: short
   replies, a refusal to volunteer ("I don't remember" for what is not in the file), the **Coach hint** button, and
   the transcript. End the session.
2. **Argument before a judge, about 1.5 min** (Custody and guardianship, "Custody hearing: the welfare of a
   seven-year-old"). Say: the judge **opens with reconciliation**, as family courts do. Answer: "My Lady, the parents
   have not been able to agree; my client asks the court to decide on the child's welfare." Then argue for the mother.
   Show: the judge also puts the father's side as **Opposing counsel**, with a different voice. Switch the language
   to **اردو** for one turn to show right-to-left Nastaliq; say plainly that voice for Urdu depends on the browser.
3. **Client interview, about 1.5 min** (Khula and dissolution, "First meeting: a wife who wants to leave"). Ask open
   questions: "Please tell me what happened." then "What does the nikahnama say about haq mehr?" Show: the client
   reveals hidden facts only to a precise question. **End and get feedback**: open the report and point out the AI-generated
   banner, five scores with quotes of your own words, "what you did not find", and "what a strong session would have
   covered". Finish on **My progress** (the chart fills as you finish sessions).

Keep the AI calls about a minute apart on the free tier. If the screen says "busy", wait and press Send again.
