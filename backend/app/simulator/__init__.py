"""Practice Simulator (FR-PS-01..04).

Role-play practice for law students and lawyers: a scenario catalogue (mock
data, invented, to be reviewed by a lawyer), a turn-by-turn dialogue with an
AI playing a witness, judge, client or counsel, rubric-based feedback, and
progress tracking. Design, flow and limits: docs/PRACTICE_SIMULATOR.md.

The simulator keeps its own SQLite database (simulator tables only), so it
works whatever DATABASE_URL points at. Users still come from the main users
table; sessions refer to them by id.
"""
