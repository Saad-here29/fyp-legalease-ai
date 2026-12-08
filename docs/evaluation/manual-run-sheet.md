# Manual Test Run Sheet — to run

Printable sheet of every case in `docs/evaluation/manual-test-cases.md` still marked
"to run". Fill in **Result** (Pass / Fail) and **Notes** as you go, then copy the finished
rows back into that file — only a person records a pass there.

Cases marked † call the LLM (Groq) and use the shared daily token budget; run them sparingly.

## AI Chat

| ID | Steps | Expected | Result | Notes |
|---|---|---|---|---|
| MT-AI-07 † | Ask a question, then "what about the appeal?" | Follow-up understood from context | | |
| MT-KB-11 | With `KB_V2=true`, ask "What is the procedure for talaq under the Muslim Family Laws Ordinance?" | Sources read "Act - s.N Heading" with a "Record in Knowledge Base" link; with `KB_V2=false` the sources look as before | | |
| MT-JUD-05 | Ask "Who gets custody of minor children after divorce?" | Answer cites statutes by [n]; any case is named as "Case name (Court, year), para N" and is one of those listed under Sources > Case law (each links to its judgment); no PLD/SCMR citations; a case that wasn't retrieved, if named, is replaced by "[case citation removed — not among the cases retrieved for this answer]" | | |

## Research

| ID | Steps | Expected | Result | Notes |
|---|---|---|---|---|
| MT-RES-02 † | Open a result | Full passage, statute title and section | | |
| MT-KB-09 | Search "custody of a minor child"; set Category Family Laws, then Jurisdiction, Source tier 1, Year 1850-1900 | Results narrow; "Filters cover laws with known metadata (N of M)" is shown; cards show Act, section and heading, tier tag and "Record in Knowledge Base" | | |
| MT-KB-10 | Same search with Year 2025-2026, then Category Excise/Taxation Laws | "No passage matches this query with these filters." and a Clear filters button | | |
| MT-JUD-03 | Search "custody of minor children welfare", choose Judgments, then set Year from 2023 and a court | One row per judgment with court, year, case number, "Paragraph N", snippet and score; Category, Jurisdiction and Source tier are hidden; year and court narrow the list; "Read judgment, para N" opens the judgment at that paragraph | | |
| MT-JUD-04 | Same search with All | Statute passages first, then a "Past relevant cases" section; statute filters still work for the statutes | | |

## Knowledge Base

| ID | Steps | Expected | Result | Notes |
|---|---|---|---|---|
| MT-KB-01 | Sign in as each role (lawyer, client, student) | "Knowledge Base" is in the sidebar for all three | | |
| MT-KB-02 | Open Knowledge Base | Laws 35, section records ~3,177, coverage "499 of 526" with "176 more are counted by the site but not listed" | | |
| MT-KB-03 | Filter by category Family Laws, then tier 1, status Under review, year 1890, title "penal" | Table narrows each time; "No law matches these filters." for a filter with no match; Clear filters restores 35 | | |
| MT-KB-04 | Open Guardians and Wards Act, 1890 | Metadata, source "LegalEase corpus (Pakistan Code-derived)", tier tag, the Pakistan Code notice, 56 sections | | |
| MT-KB-05 | Click s.17, then Copy | Full record as JSON with every spec field; Copy puts it on the clipboard | | |
| MT-KB-06 | Click Download JSON | `guardians-and-wards-act-1890.json` downloads with all its records | | |
| MT-KB-07 | Open Pakistan Penal Code, 1860; Open original. Then open Contract Act, 1872 | PPC: the user-supplied PDF opens, label "user-supplied PDF - source URL to be confirmed". Contract Act: no Open original button | | |
| MT-KB-08 | Call `/api/v1/kb/stats` signed out; request `/api/v1/kb/documents/..%2F..%2Fsecret/original` signed in | 401 signed out; 404 for the crafted id (no file outside `storage/kb/raw/`) | | |
| MT-JUD-01 | Open Knowledge Base, then the Judgments tab; filter by court Supreme Court of Pakistan, topic custody, then search "3718" | Tab shows the judgment count; rows show name, court, year, case number and topics; each filter narrows the list; "3718" finds Civil Petition No. 3718 of 2023, shown by its case number because its party names are incomplete | | |
| MT-JUD-02 | Open Shaista Habib v. Muhammad Arif Habib | Court, year, case number, judges, topics; "Staged, not yet reviewed"; the provenance note "dataset supplied by the team; original source and licence to be confirmed"; numbered paragraphs. No file path or hash anywhere on the page or in the API response | | |

## Platform

| ID | Steps | Expected | Result | Notes |
|---|---|---|---|---|
| MT-JUD-06 | Restart without `JUDGMENTS_V2`; open Knowledge Base, Research, AI Chat and `/health` | No Judgments tab, no scope switch, no Case law group; `/health` shows `"judgments_v2": false`; `/api/v1/kb/judgments` is 404 | | |

## Practice Simulator

| ID | Steps | Expected | Result | Notes |
|---|---|---|---|---|
| MT-SIM-01 | As the assigned lawyer, open Practice Simulator → one of my cases → generate the hearing brief → start the hearing from it | Brief shows the case's facts, laws and missing documents; a session starts using that brief | | |
| MT-SIM-02 | As a student, open the scenario catalogue, filter it, pick one, start a practice session | Scenario fact sheet shown; session starts; student never sees another student's fact sheet | | |
| MT-SIM-03 | During a session, play a line with "Speak" (TTS) in English and Urdu, then answer by speaking (STT) | Audio plays in a voice matching the role; the transcribed answer appears as the student's turn, Urdu using the legal glossary | | |
| MT-SIM-04 | End a session | Feedback report with a rubric score and comments; reachable again afterwards from the session list | | |
| MT-SIM-05 | Run a full hearing of at least 6-8 turns, lawyer and student modes | The opposing counsel replies on every turn, with no silent/empty turn, and starts speaking promptly (regression check for the fix in `0342f71`) | | |

## Notifications

| ID | Steps | Expected | Result | Notes |
|---|---|---|---|---|
| MT-NOT-01 | As the lawyer, set or change a case's next hearing date | The lawyer and the linked client each get a "hearing set" notification naming the case and date | | |
| MT-NOT-02 | Change a case's status (e.g. ASSIGNED → IN_PROGRESS) | The linked client gets a notification naming the new status | | |
| MT-NOT-03 | Link a client to a case by email | The client gets a "you've been added to a case" notification | | |
| MT-NOT-04 | With unread notifications, open any page | The bell shows the unread count; opening it lists the notifications, newest first | | |
| MT-NOT-05 | Open the bell, mark one notification read, then "mark all as read" | That notification's unread flag clears immediately; "mark all as read" zeroes the bell count | | |
| MT-NOT-06 | Set a case's next hearing date to 2 days from today, run the daily hearing-reminder job | The lawyer and linked client each get a hearing-reminder notification; a case due further out or already CLOSED gets none | | |
