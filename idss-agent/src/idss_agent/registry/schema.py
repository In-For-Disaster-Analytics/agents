"""Capability record: provider facts (a rebuilt cache) kept apart from iDSS judgements (reviewed overlays)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = "1"
KINDS = ("mcp_tool", "http_route", "model_configuration", "etl_piece", "human_step")
SIDE_EFFECTS = ("read", "record_write", "compute", "catalog_write", "delete", "unknown")
LINK_STATUSES = ("candidate", "reviewed", "rejected")
LINK_RELATIONS = ("serves", "realizes")
# Arguments the model never sees or sets; the runner supplies them (copied from ckan-agent-api's MCP client).
HIDDEN_ARGS = frozenset({"tapis_token", "dry_run", "confirm"})
_STRIP_KEYS = {"$schema", "$defs", "definitions", "title", "additionalProperties", "$id"}


class RegistryError(RuntimeError):
    """A safe-to-print registry failure that never carries credentials or provider response bodies."""


@dataclass
class Capability:
    """One thing a DSO service can do. Direct callability is derived by `directly_callable`, never stored."""

    # Provider facts
    id: str
    provider: str
    kind: str
    operation: str
    label: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    consumes: list[str] = field(default_factory=list)
    produces: list[str] = field(default_factory=list)
    auth: str = "unknown"
    # iDSS judgements
    side_effect: str = "unknown"
    side_effect_source: dict[str, Any] | None = None
    argument_template: list[str] | None = None
    consumes_artifacts: list[str] = field(default_factory=list)
    produces_artifacts: list[str] = field(default_factory=list)
    reviews: list[str] = field(default_factory=list)
    serves: list[dict[str, Any]] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    drift: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise RegistryError(f"Unknown capability kind: {self.kind}")
        if self.side_effect not in SIDE_EFFECTS:
            raise RegistryError(f"Unknown side effect: {self.side_effect}")

    @property
    def inputs(self) -> list[str]:
        """Everything this capability consumes, as published SVO names plus iDSS artifact types."""
        return sorted({*self.consumes, *self.consumes_artifacts})

    @property
    def outputs(self) -> list[str]:
        return sorted({*self.produces, *self.produces_artifacts})

    def reviewed_targets(self) -> set[str]:
        return {link["target"] for link in self.serves if link.get("status") == "reviewed"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider_facts": {
                "provider": self.provider,
                "kind": self.kind,
                "operation": self.operation,
                "label": self.label,
                "description": self.description,
                "input_schema": self.input_schema,
                "consumes": sorted(self.consumes),
                "produces": sorted(self.produces),
                "auth": self.auth,
            },
            "judgements": {
                "side_effect": self.side_effect,
                "side_effect_source": self.side_effect_source,
                "argument_template": self.argument_template,
                "consumes_artifacts": sorted(self.consumes_artifacts),
                "produces_artifacts": sorted(self.produces_artifacts),
                "reviews": sorted(self.reviews),
                "serves": sorted(self.serves, key=lambda x: (x["relation"], x["target"])),
                "catalog_findings": self.findings,
                "drift": self.drift,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Capability:
        facts, judged = data["provider_facts"], data["judgements"]
        return cls(
            id=data["id"],
            provider=facts["provider"],
            kind=facts["kind"],
            operation=facts["operation"],
            label=facts["label"],
            description=facts.get("description", ""),
            input_schema=facts.get("input_schema", {}),
            consumes=list(facts.get("consumes", [])),
            produces=list(facts.get("produces", [])),
            auth=facts.get("auth", "unknown"),
            side_effect=judged.get("side_effect", "unknown"),
            side_effect_source=judged.get("side_effect_source"),
            argument_template=judged.get("argument_template"),
            consumes_artifacts=list(judged.get("consumes_artifacts", [])),
            produces_artifacts=list(judged.get("produces_artifacts", [])),
            reviews=list(judged.get("reviews", [])),
            serves=list(judged.get("serves", [])),
            findings=list(judged.get("catalog_findings", [])),
            drift=list(judged.get("drift", [])),
        )


def directly_callable(cap: Capability) -> bool:
    """A capability may be called by the runner only if it is a cited read with a fixed argument template."""
    return cap.side_effect == "read" and cap.argument_template is not None


# --- MCP input schema handling: copied from ckan-agent-api/app/tools/mcp_client.py, not imported ---


def _resolve_refs(schema: Any, defs: dict[str, Any], _seen: frozenset[str] = frozenset()) -> Any:
    """Recursively inline `$ref` against `$defs`/`definitions` (cycle-guarded)."""
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            key = ref.split("/")[-1]
            if key in _seen:
                return {"type": "object"}
            target = defs.get(key)
            if target is not None:
                merged = _resolve_refs(target, defs, _seen | {key})
                extra = {k: v for k, v in schema.items() if k != "$ref"}
                if isinstance(merged, dict):
                    return {**merged, **{k: _resolve_refs(v, defs, _seen) for k, v in extra.items()}}
                return merged
        return {k: _resolve_refs(v, defs, _seen) for k, v in schema.items() if k != "$ref"}
    if isinstance(schema, list):
        return [_resolve_refs(v, defs, _seen) for v in schema]
    return schema


def _flatten_optional(prop: Any) -> Any:
    """Flatten Pydantic optional `anyOf:[T, {type:null}]` into a single nullable type."""
    if not isinstance(prop, dict):
        return prop
    variants = prop.get("anyOf") or prop.get("oneOf")
    if isinstance(variants, list):
        non_null = [v for v in variants if isinstance(v, dict) and v.get("type") != "null"]
        has_null = any(isinstance(v, dict) and v.get("type") == "null" for v in variants)
        if len(non_null) == 1:
            base = dict(non_null[0])
            for k in ("description", "title", "default"):
                if k in prop and k not in base:
                    base[k] = prop[k]
            if has_null:
                base["nullable"] = True
            return _flatten_optional(base)
    return prop


def _clean_prop(prop: Any) -> Any:
    if isinstance(prop, dict):
        return {k: _clean_prop(v) for k, v in prop.items() if k not in _STRIP_KEYS}
    if isinstance(prop, list):
        return [_clean_prop(v) for v in prop]
    return prop


def normalize_input_schema(
    input_schema: dict[str, Any] | None, *, hidden_args: frozenset[str] = HIDDEN_ARGS
) -> dict[str, Any]:
    """Resolve refs, flatten optional fields, strip unsupported keys and drop hidden arguments."""
    schema = dict(input_schema or {})
    defs = schema.get("$defs") or schema.get("definitions") or {}
    resolved = _resolve_refs(schema, defs)
    properties = dict(resolved.get("properties") or {})
    required = [r for r in (resolved.get("required") or []) if r not in hidden_args]
    out_props = {
        name: _clean_prop(_flatten_optional(prop)) for name, prop in properties.items() if name not in hidden_args
    }
    return {"type": "object", "properties": out_props, "required": required}
