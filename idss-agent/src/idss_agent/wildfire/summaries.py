"""Phase summaries and later-phase lexicons, drafted by the agent from counts (never transcript text).

- `phase_rates`: per phase, words, meetings, and for each lexicon group the rate per 10,000 words and the number of
  meetings that use it.
- `summary_messages` / `parse_summary`: the agent writes a phase summary (roles only) and its information needs from the
  phase's problem statement, this phase's and the previous phase's rates, and the previous phase's needs. A need that
  continues keeps its ID, so needs can be followed across phases. Code checks the shape and the IDs.
- `merge_lexicon`: the add-only rule the user approved for P2. Every earlier group and term stays, so counts stay
  comparable across phases; the agent's new multi-word terms and specific single words are added; generic words (said
  in more than half the phase's meetings) and words that would double-count inside an existing phrase are left out.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from idss_agent.wildfire.lexicon import count_groups
from idss_agent.wildfire.phases import PHASES, phase_of

NEED_ID = re.compile(r"^need-[a-z0-9][a-z0-9-]{1,40}$")
MIN_NEEDS, MAX_NEEDS = 4, 10
MAX_SUMMARY_WORDS = 200


def phase_rates(texts: Mapping[str, str], lexicon: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {p.id: {"label": p.label, "meetings": 0, "words": 0, "groups": {}} for p in PHASES}
    raw: dict[str, dict[str, list[int]]] = {p.id: {} for p in PHASES}
    for meeting, text in texts.items():
        phase = phase_of(meeting).id
        out[phase]["meetings"] += 1
        out[phase]["words"] += len(text.split())
        for group, count in count_groups(text, lexicon).items():
            raw[phase].setdefault(group, []).append(count)
    for phase, groups in raw.items():
        words = out[phase]["words"] or 1
        out[phase]["groups"] = {
            g: {"per_10k": round(sum(c) / words * 1e4, 1), "meetings_with": sum(1 for x in c if x)}
            for g, c in groups.items()
        }
    return out


RISE_FLOOR, FADE_CEILING = 2.0, 1.0  # per 10,000 words


def shifts(rates: Mapping[str, Any], phase: str, previous_phase: str) -> dict[str, list[str]]:
    """Groups that rose (at least doubled, and at least RISE_FLOOR now) or faded (below FADE_CEILING now, from at
    least twice that before), worked out by code so the agent does not have to judge the numbers."""
    now, before = rates[phase]["groups"], rates[previous_phase]["groups"]
    rose, faded = [], []
    for group, value in now.items():
        was = before.get(group, {}).get("per_10k", 0.0)
        if value["per_10k"] >= RISE_FLOOR and value["per_10k"] >= 2 * was:
            rose.append(f"{group} ({was} -> {value['per_10k']})")
        elif value["per_10k"] < FADE_CEILING and was >= 2 * FADE_CEILING:
            faded.append(f"{group} ({was} -> {value['per_10k']})")
    return {"rose": rose, "faded": faded}


def summary_messages(
    phase: str,
    statement: str,
    rates: Mapping[str, Any],
    previous_phase: str,
    previous_needs: Sequence[Mapping[str, str]],
    lexicon: Mapping[str, Any],
) -> list[dict[str, str]]:
    now, before = rates[phase], rates[previous_phase]
    moved = shifts(rates, phase, previous_phase)
    rows = "\n".join(
        f"- {g['name']} ({', '.join(g['terms'][:6])}): {now['groups'][g['name']]['per_10k']} per 10,000 words in "
        f"{now['groups'][g['name']]['meetings_with']} of {now['meetings']} meetings; previous phase "
        f"{before['groups'].get(g['name'], {}).get('per_10k', 0)}"
        for g in lexicon["groups"]
    )
    prev = "\n".join(f"- {n['id']}: {n['label']}" for n in previous_needs)
    system = (
        "You summarize one phase of a community's recovery after a wildfire that destroyed homes, for an assistant "
        "that will recommend analyses. You see only counts of topic words, never what anyone said, so you cannot "
        "know who raised a topic: do not attribute topics to officials, residents or anyone else. No names of "
        "people or places.\n"
        'Return only JSON: {"summary": "...", "information_needs": [{"id": "...", "label": "..."}]}.\n'
        f"- summary: 80 to {MAX_SUMMARY_WORDS - 50} words; say which topics rose or fell against the previous phase, "
        "citing the rates.\n"
        f"- information_needs: {MIN_NEEDS} to {MAX_NEEDS} questions the community needed answered in this phase, "
        "each a plain question-like label of what must be known or estimated. Reuse a previous need's id exactly "
        "when the need continues (you may reword its label for this phase). Give a new need an id of the form "
        "need-<short-words>. Every topic listed as rising must be covered by a need (a new need when no previous "
        "need covers it). Drop a previous need whose topic is listed as faded."
    )
    user = (
        f"Phase {phase} ({now['label']}): {now['meetings']} meetings, {now['words']} words.\n\n"
        f"Problem statement drafted from the meetings so far:\n{statement.strip()}\n\n"
        f"Topic groups (terms), this phase against the previous phase {previous_phase}:\n{rows}\n\n"
        f"Needs in the previous phase:\n{prev}\n\n"
        f"Rising topics: {', '.join(moved['rose']) or 'none'}\nFaded topics: {', '.join(moved['faded']) or 'none'}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_summary(reply: str, previous_ids: set[str]) -> tuple[dict[str, Any], list[str]]:
    """(summary record, problems). Problems are empty when the draft has the right shape."""
    text = re.sub(r"^```(?:json)?|```$", "", reply.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1]) if 0 <= start < end else {}
    except json.JSONDecodeError:
        data = {}
    problems: list[str] = []
    summary = data.get("summary") if isinstance(data, dict) else None
    needs = data.get("information_needs") if isinstance(data, dict) else None
    if not isinstance(summary, str) or not summary.strip():
        problems.append("no summary")
        summary = ""
    elif len(summary.split()) > MAX_SUMMARY_WORDS:
        problems.append("summary too long")
    clean: list[dict[str, Any]] = []
    for need in needs if isinstance(needs, list) else []:
        if not isinstance(need, dict):
            continue
        nid, label = str(need.get("id", "")).strip(), " ".join(str(need.get("label", "")).split())
        if not NEED_ID.match(nid) or not label or len(label) > 200 or nid in {n["id"] for n in clean}:
            problems.append(f"bad need: {nid or '(no id)'}")
            continue
        clean.append({"id": nid, "label": label, "continues": nid in previous_ids})
    if not MIN_NEEDS <= len(clean) <= MAX_NEEDS:
        problems.append(f"{len(clean)} needs; expected {MIN_NEEDS} to {MAX_NEEDS}")
    return {"summary": " ".join(summary.split()), "information_needs": clean}, problems


def merge_lexicon(
    base: Mapping[str, Any], draft: Mapping[str, Any], meetings_with: Mapping[str, int], phase_meetings: int
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Add-only merge of an agent draft into the approved lexicon; returns (lexicon, left-out terms with reasons)."""
    merged = copy.deepcopy(dict(base))
    groups = {g["name"]: g for g in merged["groups"]}
    have = {t for g in merged["groups"] for t in g["terms"]}
    left: list[dict[str, str]] = []
    for group in draft.get("groups", []):
        keep = []
        for term in group["terms"]:
            if term in have:
                continue
            single = " " not in term
            if single and meetings_with.get(term, 0) * 2 > phase_meetings:
                left.append({"term": term, "reason": "generic: said in more than half the phase's meetings"})
            elif single and any(term in t.split() for t in have):
                left.append({"term": term, "reason": "would double-count inside an existing phrase"})
            elif meetings_with.get(term, 0) < 2:
                left.append({"term": term, "reason": "said in fewer than 2 of the phase's meetings"})
            else:
                keep.append(term)
        if not keep:
            continue
        target = groups.get(group["name"])
        if target is None:
            target = {"name": group["name"], "terms": []}
            merged["groups"].append(target)
            groups[group["name"]] = target
        target["terms"] += keep
        have.update(keep)
    return merged, left
