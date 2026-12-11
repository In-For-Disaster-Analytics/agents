"""The agent revises the lexicon from the meetings' own words (the Formulation "finish" step, done by the agent).

Version 1 kept only drafted terms that were said in two or more meetings; the draft model never saw the meetings, so
words people used ("insurance", "FEMA", "permit") were never proposed. Here the agent sees, with no transcript text:
- the phase's problem statement,
- the current lexicon,
- candidate words and two-word phrases from the phase's meetings, with how often and in how many meetings each occurs.
It returns concept groups. Code then enforces the rule that matters: **every term must be a candidate or a current
term**, so the agent can group and name, but cannot invent phrases nobody said. A person reviews the result.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from idss_agent.wildfire.formulation import STOPWORDS
from idss_agent.wildfire.lexicon import capitalized_only, count_groups

_WORD = re.compile(r"[a-z][a-z'-]{2,}")
MAX_GROUPS = 12
MAX_TERMS = 12


# Words of running an online public meeting, not of its topics.
MEETING_TALK = frozenset(
    """panelist panelists recognized recognize speak speaking speaker camera chat zoom webinar unmute mute muted
    please tonight today joining join welcome hello everybody everyone meeting slide slides screen hand raised
    minutes question questions answer comment comments item agenda call""".split()
)


def _ok(word: str, names: set[str]) -> bool:
    return word not in STOPWORDS and word not in MEETING_TALK and word not in names and "'" not in word


def _grams(text: str, names: set[str]) -> Counter[str]:
    words = _WORD.findall(text.lower())
    grams = [w for w in words if _ok(w, names)]
    grams += [f"{a} {b}" for a, b in zip(words, words[1:], strict=False) if a != b and _ok(a, names) and _ok(b, names)]
    return Counter(grams)


def candidate_terms(
    texts: Mapping[str, str],
    *,
    background: Mapping[str, str] | None = None,
    min_count: int = 5,
    min_meetings: int = 2,
    max_share: float = 0.9,
    top: int = 300,
) -> list[dict[str, Any]]:
    """Words and two-word phrases (no stopword, no proper name) said at least ``min_count`` times in at least
    ``min_meetings`` of ``texts``. Ranked by how specific they are: times said, weighted down by the share of the
    ``background`` meetings (default: ``texts``) that use them; terms in at least ``max_share`` of the background
    meetings ("fire", "community", "information") are dropped. Counts only; never text."""
    background = background or texts
    names = {w.lower() for w in capitalized_only("\n".join(background.values()))}
    total: Counter[str] = Counter()
    meetings: Counter[str] = Counter()
    for text in texts.values():
        counts = _grams(text, names)
        total.update(counts)
        meetings.update(counts.keys())
    spread: Counter[str] = Counter()
    for text in background.values():
        spread.update(_grams(text, names).keys())
    n = len(background)
    scored = []
    for term, count in total.items():
        share = spread[term] / n
        if count >= min_count and meetings[term] >= min_meetings and share < max_share:
            scored.append((count * math.log((1 + n) / (1 + spread[term])), term, count))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [{"term": t, "count": c, "meetings": meetings[t]} for _, t, c in scored[:top]]


def revise_messages(
    statement: str, lexicon: Mapping[str, Any], candidates: list[dict[str, Any]], meetings: int
) -> list[dict[str, str]]:
    current = "\n".join(f"- {g['name']}: {', '.join(g['terms'])}" for g in lexicon["groups"])
    words = "\n".join(f"{c['term']} ({c['count']}, {c['meetings']})" for c in candidates)
    return [
        {
            "role": "system",
            "content": (
                "You build controlled vocabularies for counting concepts in meeting transcripts. You may only use "
                "terms from the lists you are given; never write a new phrase."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Problem statement:\n{statement.strip()}\n\n"
                f"Current lexicon (concept group: terms):\n{current}\n\n"
                f"Words and phrases said in these {meetings} meetings, as: term (times said, meetings):\n{words}\n\n"
                f"Revise the lexicon into at most {MAX_GROUPS} concept groups, each a recovery topic or information "
                "need the decision-makers face (not a kind of person or organization, and not a science field). "
                f"Give each group up to {MAX_TERMS} terms, chosen only from the current lexicon or the list above, "
                "exactly as written there. Prefer terms that clearly signal the topic; leave out words with many "
                "meanings, person names and words about running the meeting. A term belongs to one group only. "
                "Return only JSON: "
                '{"groups": [{"name": "...", "description": "one sentence", "terms": ["..."]}]}'
            ),
        },
    ]


def parse_groups(reply: str) -> list[dict[str, Any]]:
    start, end = reply.find("{"), reply.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the reply")
    groups = json.loads(reply[start : end + 1]).get("groups")
    if not isinstance(groups, list):
        raise ValueError("the reply has no groups list")
    return groups


def enforce(
    groups: list[dict[str, Any]], lexicon: Mapping[str, Any], candidates: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Keep only allowed terms (a candidate or a current term), each in one group; drop empty groups.
    Returns the lexicon draft and the rejected terms with the reason."""
    allowed = {c["term"] for c in candidates} | {t.lower() for g in lexicon["groups"] for t in g["terms"]}
    seen: set[str] = set()
    rejected: list[dict[str, str]] = []
    out = []
    for group in groups[:MAX_GROUPS]:
        if not isinstance(group, dict) or not isinstance(group.get("name"), str) or not group["name"].strip():
            continue
        terms = []
        for raw in (group.get("terms") or [])[:MAX_TERMS]:
            term = " ".join(str(raw).lower().split())
            if term not in allowed:
                rejected.append({"group": group["name"], "term": term, "reason": "not in the lists"})
            elif term in seen:
                rejected.append({"group": group["name"], "term": term, "reason": "already in another group"})
            else:
                seen.add(term)
                terms.append(term)
        if terms:
            description = group.get("description") if isinstance(group.get("description"), str) else ""
            out.append({"name": group["name"].strip()[:60], "description": description.strip()[:300], "terms": terms})
    return {"schema_version": 1, "groups": out}, rejected


def review_rows(draft: Mapping[str, Any], lexicon: Mapping[str, Any], texts: Mapping[str, str]) -> list[dict[str, Any]]:
    """One row per term for the person reviewing: where it came from, times said, meetings."""
    old = {t.lower() for g in lexicon["groups"] for t in g["terms"]}
    rows = []
    for group in draft["groups"]:
        for term in group["terms"]:
            single = {"groups": [{"name": "t", "terms": [term]}]}
            per = [count_groups(t, single)["t"] for t in texts.values()]
            rows.append(
                {
                    "group": group["name"],
                    "term": term,
                    "source": "version 1" if term in old else "meetings",
                    "times_said": sum(per),
                    "meetings": sum(1 for n in per if n),
                }
            )
    return rows
