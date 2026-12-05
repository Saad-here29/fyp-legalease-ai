# Practice Simulator: demo cheat sheet

**Start (about a minute).** Open PowerShell anywhere and run:
`powershell -ExecutionPolicy Bypass -File D:\Projects\fyp-legalease-ai\scripts\start_simulator.ps1`
Wait for "The Practice Simulator is running", then open **http://127.0.0.1:5183/login** in **Chrome or Edge**.
**Stop:** the same command with `-Stop` on the end. It never touches ports 8000/5173 or other programs.
The AI needs `GROQ_API_KEY` in `backend\.env`. The server voices (edge-tts) and Whisper need the internet.

**Logins** (password for both: `Demo@12345`): **demo.student@example.com** (gentle judge, Coach hint, elapsed clock) and
**demo.lawyer@example.com** (strict judge, countdown, no hints). Click **Practice Simulator** in the left menu.

**How it works now.** The top of the page is **My cases** (MOCK cases, marked so): press **Prepare for hearing**, choose your
side, where to start, the judge's strictness, the language and the voice input, then read the **case brief** and press
**Begin the hearing**. The AI plays the judge, the opposing counsel, the opposing party and the witnesses, each in its own
voice. Use the **stage bar** under the courtroom to call a witness, move to final arguments, and ask for the judge's order.
Legend: **✔** seen working with the real model in my tests; **○** expected from the design, not run with the real model;
**▲** built and tested only with a canned model or a fake device. The AI's words vary a little each time.

**Microphone.** Hold the big round button (or Space), speak, let go: the words appear in the box at once. **Done speaking**
also stops it, and it stops by itself after about 1.5 s of silence (30 s at most). Fix the words, then press **Send**.
Two voice paths, chosen in the setup or at the top of the session: **Browser mic** (Chrome) and **Server (Whisper)**.
In Urdu with Whisper, a line says which legal terms the glossary corrected. Typing always works.

## 1. Cross-examine the paternal aunt (set up from "Quick start", or Prepare for hearing, "Examine a witness")
You act for the mother, Mehwish. Shaheen Bibi, the father's sister, is in the box; the judge invites you to cross-examine.

| You say | The AI should answer | |
|---|---|---|
| How many times did you visit Hamza last year? | "I visited him twice last year." | ✔ |
| Who told you that the child was neglected? | "My brother told me that." | ✔ |
| When was your last visit? | About eight months ago | ○ |
| Where did you stay when you visited? | "I don't remember." (not in her file) | ○ |
| Is there a dispute between you and the mother's family over a plot? | She admits a dispute over a plot | ○ |

Then **Call this witness** with Ms Rukhsana Javed (the teacher, your own witness: you examine), **Move to final arguments**,
**Ask for the judge's order** ✔ (English, a three-sentence order), then **End and get feedback**.

## 2. The custody hearing (Prepare for hearing, "The whole hearing")
Case called by the reader, the gavel, the opposing counsel (Mr Tahir Mahmood) opens with the father's case, the judge asks
for your response and **starts with reconciliation** ▲ (the scripted opening is tested; the judge's reply to your first line
was seen with the real model ✔). Say:

| You say | The AI should do | |
|---|---|---|
| My Lady, the parents have tried to talk but could not agree; my client is willing to try again through the elders. | The judge asks which elders and what concrete steps | ✔ (earlier build) |
| Hamza is settled with his mother and his school report shows steady improvement. | The judge asks to produce the report; the opposing counsel may put the father's side | ✔ |
| Press **Objection**, then add: The question about my client's remarriage is irrelevant. | The judge rules at once and the gavel taps | ✔ (earlier build) |
| Ask about travel: how many days a month is Kamran away from home? | The judge may put the question to Kamran, who answers from his file | ○ |

Also try the judge's strictness (gentle / standard / strict) and **Two lawyers, one laptop** (under "Earlier drills and interviews").

## 3. The khula hearing (Prepare for hearing on "Khula: dissolution of a marriage", side: Ayesha)
You act for the wife. The husband, Bilal, is the opposing party at the right-hand table. Try, in order: the reconciliation
answer; "Mr Bilal, did you pay household expenses in the last year?"; the unpaid haq mehr; the second marriage and the Arbitration
Council. Call Ayesha's father (your witness) and the husband's brother (cross-examination). **Not run with the real model**
(only the custody case was); the screens and flow were tested with a canned model ▲.

**Urdu:** choose اردو in the setup. Try typing Roman Urdu: *meri muwakkila khula chahti hai kyunke shohar ne nafaqa nahi diya.* → the
judge answered in Urdu script ✔ (Roman Urdu input, real model, one run). Urdu voices: only four exist, so roles also differ by pitch.

## If something goes wrong
- **No sound / "The server voice could not be reached":** the screen says so and uses the browser voice or text. Check the internet,
  the **Voice on/off** and **Gavel on/off** buttons, the laptop volume, and that you pressed **Begin the hearing** (browsers need a click
  before they play sound). The Urdu voice service drops requests now and then; try again.
- **"Server speech recognition is busy / not available":** Groq's Whisper limit or the key; switch to **Browser mic** or type.
- **No microphone / "Voice input is not available":** use Chrome or Edge, allow the microphone in the address bar. Or type.
- **"The simulator is busy right now":** Groq's free limit (8,000 tokens a minute). Wait about a minute and press Send again.
- **"The AI service is not set up":** `GROQ_API_KEY` is missing in `backend\.env`. Add it, run the start command with `-Stop`, start again.
- **Page stuck or blank:** press F5 (the session is saved). If the AI never answers, press **End and get feedback**.
- Scores are written by an AI from a fixed rubric: a learning aid, not an assessment. All cases are invented mock data, to be reviewed by a lawyer.
