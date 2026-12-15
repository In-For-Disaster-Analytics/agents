"""Deterministic chaining over consumes/produces edges, and the plan checker that shares its binding rule.

A node is an SVO name or an iDSS artifact type. A step's inputs are bound when every node it consumes is available:
supplied at the start, or produced by an earlier step. `unbound_inputs` is the one binding rule; `find_chain` uses it to
mark unfilled links, and `check_plan` uses it to find broken bindings.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from idss_agent.registry.schema import Capability

MAX_CHAINS = 3
MAX_DEPTH = 8


def unbound_inputs(steps: list[Capability], available: Iterable[str] = ()) -> list[tuple[str, str]]:
    """Return (capability id, node) for each consumed node that no earlier step or starting input provides."""
    have = set(available)
    missing: list[tuple[str, str]] = []
    for cap in steps:
        missing.extend((cap.id, node) for node in cap.inputs if node not in have)
        have.update(cap.outputs)
    return missing


@dataclass
class Chain:
    steps: list[str]
    gaps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"steps": self.steps, "unfilled_links": self.gaps}


def _producers(caps: list[Capability]) -> dict[str, list[Capability]]:
    index: dict[str, list[Capability]] = {}
    for cap in sorted(caps, key=lambda c: c.id):
        for node in cap.outputs:
            index.setdefault(node, []).append(cap)
    return index


def _expand(
    cap: Capability,
    source: str,
    index: dict[str, list[Capability]],
    trail: frozenset[str],
    depth: int,
) -> tuple[list[Capability], list[str]]:
    """Steps (dependencies first) and unfilled nodes needed to run `cap`; each input takes its best producer."""
    steps: list[Capability] = []
    gaps: list[str] = []
    for node in cap.inputs:
        if node == source:
            continue
        options = [] if depth >= MAX_DEPTH else [p for p in index.get(node, []) if p.id not in trail and p is not cap]
        if not options:
            gaps.append(node)
            continue
        built = [_expand(p, source, index, trail | {cap.id}, depth + 1) for p in options]
        best = min(range(len(built)), key=lambda i: (len(built[i][1]), len(built[i][0]), options[i].id))
        sub_steps, sub_gaps = built[best]
        steps.extend(s for s in sub_steps if s not in steps)
        if options[best] not in steps:
            steps.append(options[best])
        gaps.extend(g for g in sub_gaps if g not in gaps)
    return steps, gaps


def find_chain(
    capabilities: Iterable[Capability], source: str, target: str, max_chains: int = MAX_CHAINS
) -> list[Chain]:
    """Up to three chains from `source` to `target`, fewest unfilled links first. Offline and deterministic."""
    caps = list(capabilities)
    if source == target:
        return [Chain(steps=[])]
    index = _producers(caps)
    chains: list[tuple[int, int, str, Chain]] = []
    for final in index.get(target, []):
        steps, gaps = _expand(final, source, index, frozenset(), 0)
        ids = [s.id for s in [*steps, final]]
        ordered = list(dict.fromkeys(ids))
        chains.append((len(gaps), len(ordered), final.id, Chain(steps=ordered, gaps=sorted(set(gaps)))))
    if not chains:
        return [Chain(steps=[], gaps=[target])]
    chains.sort(key=lambda item: item[:3])
    return [item[3] for item in chains[:max_chains]]


@dataclass
class PlanCheck:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def check_plan(plan: Mapping[str, Any], registry: Mapping[str, Capability]) -> PlanCheck:
    """Machine checks on a plan document: invented IDs, broken bindings, missing human steps, unreviewed links.

    The plan has `steps` (each `{"capability": id, "claims": [{"relation", "target", "status"}]}`), optional
    `inputs` (nodes supplied at the start) and `gaps` (nodes the plan names as unfillable). A named gap passes.
    """
    result = PlanCheck()
    gaps = set(plan.get("gaps", []))
    entries = list(plan.get("steps", []))
    ids = [entry.get("capability") for entry in entries]
    for cap_id in ids:
        if cap_id not in registry:
            result.errors.append(f"invented capability id: {cap_id}")
    if result.errors:
        return result
    caps = [registry[i] for i in ids]
    for cap_id, node in unbound_inputs(caps, [*plan.get("inputs", []), *gaps]):
        result.errors.append(f"broken binding: {cap_id} needs {node}, which no earlier step or named gap provides")
    for position, cap in enumerate(caps):
        for node in cap.outputs:
            reviewers = [r for r in registry.values() if r.kind == "human_step" and node in r.reviews]
            later = {c.id for c in caps[position + 1 :]}
            if reviewers and not any(r.id in later for r in reviewers) and node not in gaps:
                result.errors.append(f"missing human step: {cap.id} output {node} needs {reviewers[0].id}")
        if cap.kind == "model_configuration" and not cap.consumes and not cap.produces:
            result.warnings.append(f"{cap.id} records no variables, so its bindings cannot be checked")
    for entry in entries:
        cap = registry[entry["capability"]]
        for claim in entry.get("claims", []):
            if claim.get("status") == "reviewed" and claim.get("target") not in cap.reviewed_targets():
                link = f"{cap.id} {claim.get('relation')} {claim.get('target')}"
                result.errors.append(f"unreviewed link cited as fact: {link}")
    return result
