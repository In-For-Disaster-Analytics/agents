"""Ranked search over a registry snapshot. Offline: no network and no model."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from idss_agent.registry.schema import Capability, directly_callable

MAX_RESULTS = 8
SUMMARY_LIMIT = 120
_STOP = frozenset(
    "a an and as at by for from in into is of on or the to with what which that this need needs get".split()
)
# Weights: exact variable/artifact match is strongest, then name words, then description words.
EXACT_WEIGHT = 6.0
NAME_WEIGHT = 3.0
TEXT_WEIGHT = 1.0
REVIEWED_SERVES_BOOST = 4.0


def _words(text: str) -> set[str]:
    """Lowercase word set; underscores split so `recording_collection__audio` yields recording, collection, audio."""
    return {w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) > 1 and w not in _STOP}


def _name_text(cap: Capability) -> str:
    return " ".join([cap.label, cap.operation, cap.id, *cap.inputs, *cap.outputs])


def score(
    cap: Capability,
    need: str,
    consumes: Iterable[str] = (),
    produces: Iterable[str] = (),
    serves: str | None = None,
) -> float:
    """Text match, exact SVO/artifact match, and a boost for REVIEWED serves links only (candidates add nothing)."""
    need_words = _words(need)
    total = NAME_WEIGHT * len(need_words & _words(_name_text(cap)))
    total += TEXT_WEIGHT * len(need_words & _words(cap.description))
    total += EXACT_WEIGHT * sum(1 for x in consumes if x in cap.inputs)
    total += EXACT_WEIGHT * sum(1 for x in produces if x in cap.outputs)
    reviewed = cap.reviewed_targets()
    if serves and serves in reviewed:
        total += REVIEWED_SERVES_BOOST
    elif need_words and any(need_words & _words(t.split(":")[-1]) for t in reviewed):
        total += REVIEWED_SERVES_BOOST / 2
    return total


def short_record(cap: Capability) -> dict[str, Any]:
    """The compact form the agent sees in search results."""
    return {
        "id": cap.id,
        "label": cap.label,
        "kind": cap.kind,
        "side_effect": cap.side_effect,
        "directly_callable": directly_callable(cap),
        "consumes": cap.inputs,
        "produces": cap.outputs,
        "provider_text": cap.description[:SUMMARY_LIMIT],
    }


def find_capabilities(
    capabilities: Iterable[Capability],
    need: str,
    consumes: Iterable[str] = (),
    produces: Iterable[str] = (),
    serves: str | None = None,
    limit: int = MAX_RESULTS,
) -> list[dict[str, Any]]:
    consumes, produces = list(consumes), list(produces)
    ranked = []
    for cap in capabilities:
        value = score(cap, need, consumes, produces, serves)
        if value > 0:
            ranked.append((-value, cap.id, cap))
    ranked.sort(key=lambda item: item[:2])
    return [short_record(cap) for _, _, cap in ranked[: min(limit, MAX_RESULTS)]]
