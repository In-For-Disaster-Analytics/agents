"""The agent drafts the Formulation problem statement from a phase digest (decision 2026-12-10).

The digest is built locally with no model: per meeting, its title, date, length and most distinctive
words within the phase. Only meetings up to the end of the phase are used (no future leakage).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping

from idss_agent.wildfire.phases import PHASES, meeting_date, meetings_up_to

STOPWORDS = frozenset(
    """a about above after again all also am an and any are as at be because been before being below between both
    but by can could did do does doing down during each few for from further get got going gonna had has have having
    he her here hers him his how i if in into is it its just know like make me more most my no nor not now of off on
    once one only or other our ours out over own really right said same say see she should so some such than that
    thank thanks the their them then there these they thing things think this those through to too under until up
    us very want was we well were what when where which while who whom why will with would yeah yes you your yours
    okay ok um uh oh lot lots go come take way kind sure mean need us also back time first two three people""".split()
)
_TOKEN = re.compile(r"[a-z][a-z'-]{2,}")


def distinctive_words(texts: Mapping[str, str], top: int = 15) -> dict[str, list[str]]:
    """Top words per meeting by term frequency times inverse meeting frequency, within the given meetings."""
    tokens = {m: [w for w in _TOKEN.findall(t.lower()) if w not in STOPWORDS] for m, t in texts.items()}
    df: Counter[str] = Counter()
    for words in tokens.values():
        df.update(set(words))
    n = len(tokens)
    out = {}
    for meeting, words in tokens.items():
        tf = Counter(words)
        scored = {w: c * math.log((1 + n) / (1 + df[w])) for w, c in tf.items() if c >= 3}
        out[meeting] = [w for w, _ in sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]
    return out


def phase_digest(transcripts: Mapping[str, Mapping[str, object]], phase_id: str) -> list[dict[str, object]]:
    meetings = meetings_up_to(list(transcripts), phase_id)
    texts = {m: str(transcripts[m].get("text", "")) for m in meetings}
    words = distinctive_words(texts)
    return [
        {
            "date": meeting_date(m).isoformat(),
            "title": m[11:].replace("-", " "),
            "minutes": round(float(transcripts[m].get("duration_s") or 0) / 60),
            "distinctive_words": words[m],
        }
        for m in meetings
    ]


def problem_statement_messages(digest: list[dict[str, object]], phase_id: str) -> list[dict[str, str]]:
    phase = next(p for p in PHASES if p.id == phase_id)
    lines = "\n".join(
        f"- {d['date']} | {d['title']} | {d['minutes']} min | {', '.join(d['distinctive_words'])}" for d in digest
    )
    return [
        {
            "role": "system",
            "content": (
                "You frame decision problems for a decision support system. You write one problem statement that "
                "a lexicon-drafting tool will use to find the concepts in meeting transcripts. Use only what the "
                "meeting list shows; do not use knowledge of events after the last meeting date."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Public meetings after the Marshall Fire (Boulder County, Colorado, December 30, 2021), "
                f"{phase.label} phase, {phase.start.isoformat()} to {phase.end.isoformat()}. Each line: date | "
                f"title | length | most distinctive words in that meeting.\n{lines}\n\n"
                "Write the problem statement: 2 to 4 sentences naming who is deciding, the decisions they face, and "
                "the information and analyses that would support those decisions, as these meetings show them. "
                "Then, on a new line starting 'Concepts:', list 6 to 10 short concept names the meetings cover. "
                "No preamble."
            ),
        },
    ]
