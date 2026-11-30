# Practice Simulator: demo cheat sheet

**Start (about a minute).** Open PowerShell anywhere and run:
`powershell -ExecutionPolicy Bypass -File D:\Projects\fyp-legalease-ai\scripts\start_simulator.ps1`
Wait for "The Practice Simulator is running", then open **http://127.0.0.1:5183/login** in **Chrome or Edge**.
**Stop:** the same command with `-Stop` on the end (or close the two windows it opened). It never touches ports 8000/5173 or other programs.
The AI needs `GROQ_API_KEY` in `backend\.env`.

**Logins** (password for both: `Demo@12345`): **demo.student@example.com** (student: patient AI, Coach hint button, elapsed clock) and
**demo.lawyer@example.com** (lawyer: hostile witness, interrupting judge, countdown, no hints). Click **Practice Simulator** in the left menu.

**Microphone.** Allow it when Chrome asks. **Hold the big round button (or hold Space) and speak, then let go.** Your words appear in the box
under "What I heard": fix them if needed, then press **Send** (or Enter). Typing always works. Press **اردو** (top of the screen) for Urdu.
Legend: **✔** seen working with the real model in my tests; **○** expected from the design, not re-run since the last change. The AI's words vary a little each time.

## 1. Cross-examining the paternal aunt (Custody and guardianship, Cross-examination)
You are the mother's counsel. The witness is Hamza's father's sister. Say, in order:

| You say | The AI should answer | |
|---|---|---|
| How many times did you visit Hamza last year? | "I visited Hamza twice last year." | ✔ |
| When was your last visit? | About eight months ago | ✔ |
| Who told you that the child was neglected? | Her brother, the child's father | ✔ |
| Where did you stay when you visited? | "I don't remember." (it is not in her file) | ✔ |
| Have you seen his school report? | "I don't remember." | ✔ |
| Is there a dispute between you and the mother's family over a plot? | She admits a dispute over a plot | ○ |

**Urdu:** آپ نے پچھلے سال بچے سے کتنی بار ملاقات کی؟ → one short Urdu answer: twice, the last time about eight months ago ○ (seen with the real model before the last redesign). Finish with **End and get feedback**.

## 2. The custody hearing before the judge (Custody and guardianship, Oral argument)
You are the mother's counsel. The court opens: the reader says "All rise", the gavel taps, the judge asks about **reconciliation** first.

| You say | The AI should do | |
|---|---|---|
| My Lady, the parents have tried to talk but could not agree; my client is willing to try again through the elders. | The judge asks which elders and what concrete steps | ✔ |
| My client asks the court to leave Hamza with his mother, because his welfare is best served where he is settled. | The judge asks for the legal basis and the evidence | ✔ |
| Press **Objection**, then add: The question about my client's remarriage is irrelevant to the welfare of the child. | The judge rules at once ("Objection overruled; ...") and the gavel taps | ✔ |
| The child's school report shows steady improvement since the separation, and the stepfather has accepted him in writing. | The judge asks to produce the reports; the father's counsel (right table) may put the father's side | ○ |

**Urdu:** ہم درخواست کرتے ہیں کہ حمزہ ماں کے پاس رہے کیونکہ بچے کی بہتری اسی گھر میں ہے جہاں وہ مطمئن ہے۔ → the judge asks for documentary proof ✔.
*Optional:* in the library press **Two lawyers, one laptop** instead: two people take turns with Lawyer A's and Lawyer B's buttons, one AI judge answers both, and each gets separate feedback.

## 3. The first client meeting with Ayesha Nadeem (Khula and dissolution, Client interview)
The screen says "Interview in chambers": you and the client at a desk (no judge, no gavel). Ask:

| You say | The AI should answer | |
|---|---|---|
| Please tell me in your own words what happened. | She married in 2017, her husband works at a car showroom, she has been with her parents for four months | ✔ |
| What does the nikahnama say about haq mehr? | Rs 500,000, never paid | ○ |
| Has your husband paid household expenses recently? | He stopped about fourteen months ago | ○ |
| Has he married again, or sent you any written notice of talaq? | A second wife eight months ago; no written notice | ○ |

**Urdu:** آپ مجھے اپنے الفاظ میں بتائیں کہ کیا ہوا؟ → she should answer in Urdu from what she already says openly. **Not tested with the real model.**
She tells you hidden facts only when you ask about them. Finish with **End and get feedback**, then open **My progress**.

## If something goes wrong
- **No microphone / "Voice input is not available":** use Chrome or Edge; allow the microphone in the address bar; it needs the internet. Or just type: typed answers work the same.
- **"The simulator is busy right now":** Groq's free limit (8,000 tokens a minute). Wait about a minute and press Send again; your answer stays in the box.
- **"The AI service is not set up":** `GROQ_API_KEY` is missing in `backend\.env`. Add it, run the start command with `-Stop`, then start again.
- **No sound:** check **Voice on/off** and **Gavel on/off** at the top, the laptop volume, and that the tab is not muted. "No Urdu voice is installed" is normal: Urdu replies are then text only.
- **Page stuck or blank:** press F5 (the session is saved). If the AI never answers, press **End and get feedback**. Still stuck: `-Stop`, then start again.
- **"Port ... is already in use":** another program has 8010 or 5183. Nothing was stopped; close it or use the other ports the message prints.
- Scores are written by an AI from a fixed rubric: a learning aid, not an assessment. All scenarios are invented mock data, to be reviewed by a lawyer.
