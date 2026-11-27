"""Records left out of the migration on purpose, each with the reason.

    object,key,reason
    Account,A-1010,Closed in 2024. Membership team decided not to migrate it.
    Contact,P-2031,Test record from the legacy system

A record on this list is not counted as missing, and `simulate` doesn't report its problems.
A reason is required: "missing, but on the list" is only an answer if the list says why.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .describe import ConfigError
from .mapping import Project, read_csv


@dataclass
class Exclusions:
    reasons: dict[str, dict[str, str]] = field(default_factory=dict)  # object -> key -> reason

    def keys(self, obj: str) -> dict[str, str]:
        return self.reasons.get(obj, {})


def load_exclusions(path: Path | None, project: Project) -> Exclusions:
    if path is None:
        return Exclusions()
    src = read_csv(path, {"object", "key", "reason"})
    out: dict[str, dict[str, str]] = {}
    for i, row in enumerate(src.rows, start=2):
        obj, key, reason = (row.get(c, "").strip() for c in ("object", "key", "reason"))
        if obj not in project.objects:
            raise ConfigError(f"{path} line {i}: {obj!r} isn't an object in the mapping")
        if not key:
            raise ConfigError(f"{path} line {i}: no key")
        if not reason:
            raise ConfigError(f"{path} line {i}: {obj} {key} has no reason")
        if key in out.setdefault(obj, {}):
            raise ConfigError(f"{path} line {i}: {obj} {key} is listed twice")
        out[obj][key] = reason
    return Exclusions(out)
