"""Durable reported-token accounting for the approved local inference trial."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from idss_agent.private import read_private_json, replace_private_json, write_new_private_json
from idss_agent.services import TrialError


@dataclass
class UsageLedger:
    path: Path
    private_root: Path
    ceiling: int
    prior_reserved: int
    newly_reported: int = 0
    usage_unknown: bool = False

    @classmethod
    def open(cls, path: Path, private_root: Path, *, ceiling: int, prior_reserved: int) -> UsageLedger:
        if path.exists() or path.is_symlink():
            data = read_private_json(path, private_root)
            if data.get("ceiling") != ceiling:
                raise TrialError("Usage ledger budget differs from the approved trial")
            ledger = cls(
                path,
                private_root,
                ceiling,
                int(data.get("prior_reserved", 0)),
                int(data.get("newly_reported", 0)),
                bool(data.get("usage_unknown", False)),
            )
        else:
            ledger = cls(path, private_root, ceiling, prior_reserved)
            write_new_private_json(path, ledger.snapshot(), private_root)
        ledger.before_call()
        return ledger

    def snapshot(self) -> dict:
        return {
            "ceiling": self.ceiling,
            "prior_reserved": self.prior_reserved,
            "newly_reported": self.newly_reported,
            "usage_unknown": self.usage_unknown,
        }

    def before_call(self) -> None:
        if self.usage_unknown:
            raise TrialError("A previous model response omitted usage; budget needs review")
        if self.prior_reserved + self.newly_reported >= self.ceiling:
            raise TrialError("Aggregate reported-token stop threshold reached")

    def record(self, tokens: int) -> None:
        if tokens <= 0:
            self.mark_unknown()
            raise TrialError("Inference provider did not report per-call token usage")
        self.newly_reported += tokens
        replace_private_json(self.path, self.snapshot(), self.private_root)
        self.before_call()

    def mark_unknown(self) -> None:
        self.usage_unknown = True
        replace_private_json(self.path, self.snapshot(), self.private_root)
