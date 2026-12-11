"""Freeze lexicon version 1 from Formulation drafts (spec Part 1 step 4; issue #30's rule).

A term is kept only if it occurs word for word in at least ``min_meetings`` meetings of the phase the
drafts read. Drafts are merged by group name; a term is kept in the first group that proposes it.
Groups left with no term are dropped. No model is involved.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping

from idss_agent.wildfire.formulation import STOPWORDS


def freeze_lexicon(
    grounding_rows: Iterable[Mapping[str, str]], *, min_meetings: int = 2, name: str = "marshall_fire_p1_v1"
) -> dict[str, object]:
    groups: dict[str, list[str]] = {}
    labels: dict[str, str] = {}
    seen: set[str] = set()
    for row in grounding_rows:
        label = row["group"].strip()
        key = label.lower()
        labels.setdefault(key, label)
        term = row["term"].strip().lower()
        if int(row.get("n_documents") or 0) < min_meetings or term in seen:
            continue
        seen.add(term)
        groups.setdefault(key, []).append(term)
    return {
        "schema_version": 1,
        "name": name,
        "rule": f"terms found word for word in at least {min_meetings} meetings",
        "groups": [{"name": labels[k], "terms": terms} for k, terms in groups.items() if terms],
    }


def count_groups(text: str, lexicon: Mapping[str, object]) -> dict[str, int]:
    """Exact, case-insensitive, whole-phrase counts per lexicon group (what dictionary scoring does)."""
    low = text.lower()
    out: dict[str, int] = {}
    for group in lexicon["groups"]:  # type: ignore[index]
        total = 0
        for term in group["terms"]:
            total += len(re.findall(r"(?<![\w'])" + re.escape(term.lower()) + r"(?![\w'])", low))
        out[group["name"]] = total
    return out


def new_vocabulary(
    phase_text: str,
    baseline_text: str,
    lexicon: Mapping[str, object],
    *,
    top: int = 20,
    min_count: int = 15,
    proper_names: Iterable[str] = (),
) -> list[tuple[str, float]]:
    """Words much more frequent (per word) in a phase than in the baseline phase and absent from the lexicon.

    Score is the log ratio of rates with add-one smoothing. ``proper_names`` (words that only ever appear
    capitalized, such as first names) are left out: they are people, not themes. Reported, never added to the
    lexicon silently.
    """
    token = re.compile(r"[a-z][a-z'-]{2,}")
    known = {n.lower() for n in proper_names} | {
        w for g in lexicon["groups"] for t in g["terms"] for w in t.lower().split()
    }  # type: ignore[index]
    a = Counter(w for w in token.findall(phase_text.lower()) if w not in STOPWORDS)
    b = Counter(w for w in token.findall(baseline_text.lower()) if w not in STOPWORDS)
    na, nb = sum(a.values()) or 1, sum(b.values()) or 1
    scored = {
        w: math.log(((c + 1) / na) / ((b[w] + 1) / nb)) for w, c in a.items() if c >= min_count and w not in known
    }
    return sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))[:top]


def capitalized_only(text: str) -> set[str]:
    """Words that appear only capitalized in the text (names of people and places)."""
    caps = set(re.findall(r"\b([A-Z][a-z]{2,})\b", text))
    lower = set(re.findall(r"\b([a-z]{3,})\b", text))
    return {w for w in caps if w.lower() not in lower}
