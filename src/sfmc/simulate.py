"""Before the load: which records would Salesforce refuse, and why.

Nothing is written anywhere. The destination's rules come from describe files on disk, the
data from the source CSVs, so this can run as often as you like while the mapping and the
cleanup are being worked out.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .exclusions import Exclusions
from .mapping import Project, Source, transform

# What each code means, in the words used in the report.
CODES = {
    "NO_SOURCE": "required in Salesforce, and nothing in the mapping feeds it",
    "EMPTY": "required in Salesforce, and blank in this record",
    "TOO_LONG": "longer than the Salesforce field allows",
    "BAD_VALUE": "not a valid value for the field's type",
    "BAD_PICKLIST": "not allowed by a restricted picklist",
    "UNMAPPED_CODE": "a source code with no entry in the mapping's translation",
    "MISSING_KEY": "the record has no migration key",
    "DUPLICATE_KEY": "the migration key appears on more than one source record",
    "ORPHAN": "the parent this record points to isn't in the parent's source",
    "PARENT_FAILS": "the parent record would itself fail, so this one would too",
    "PARENT_EXCLUDED": "the parent is on the exclusions list, so this record would have no parent",
}


@dataclass
class RowIssue:
    key: str
    row: int        # 1-based data row in the source CSV (header is row 0)
    field: str
    code: str
    detail: str
    value: str | None


@dataclass
class ObjectSim:
    name: str
    total: int = 0
    clean: int = 0
    excluded: int = 0
    failing_keys: set[str] = field(default_factory=set)
    issues: list[RowIssue] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)   # (field, code) -> records

    @property
    def ok(self) -> bool:
        return self.total == self.clean + self.excluded


def simulate(
    project: Project, sources: dict[str, Source], exclusions: Exclusions | None = None,
) -> dict[str, ObjectSim]:
    """Records on the exclusions list are counted as excluded and not checked."""
    exclusions = exclusions or Exclusions()
    results: dict[str, ObjectSim] = {}
    source_keys = {
        name: {(r.get(o.source_key) or "").strip() for r in sources[name].rows}
        for name, o in project.objects.items()
    }
    for obj in project.objects.values():
        src = sources[obj.name]
        res = ObjectSim(name=obj.name, total=len(src.rows))
        key_counts = Counter((r.get(obj.source_key) or "").strip() for r in src.rows)
        unmapped_required = [
            f.name for f in obj.describe.fields.values()
            if f.required and f.name not in {s.target for s in obj.fields}
        ]

        for i, row in enumerate(src.rows, start=1):
            t = transform(obj, row)
            if t.key and t.key in exclusions.keys(obj.name):
                res.excluded += 1
                continue
            found: list[tuple[str, str, str, str | None]] = list(t.issues)

            if not t.key:
                found.append((obj.target_key, "MISSING_KEY", CODES["MISSING_KEY"], None))
            elif key_counts[t.key] > 1:
                found.append((
                    obj.target_key, "DUPLICATE_KEY",
                    f"key used by {key_counts[t.key]} source records", None,
                ))

            for name in unmapped_required:
                found.append((name, "NO_SOURCE", CODES["NO_SOURCE"], None))
            for spec in obj.fields:
                if obj.describe.field(spec.target).required and t.values.get(spec.target) is None:
                    found.append((spec.target, "EMPTY", CODES["EMPTY"], None))

            for spec in obj.lookups:
                parent_key = t.values.get(spec.target)
                if parent_key is None:
                    continue
                if parent_key not in source_keys[spec.lookup]:
                    found.append((spec.target, "ORPHAN", CODES["ORPHAN"], parent_key))
                elif parent_key in exclusions.keys(spec.lookup):
                    found.append((spec.target, "PARENT_EXCLUDED", CODES["PARENT_EXCLUDED"], parent_key))
                elif spec.lookup != obj.name and parent_key in results[spec.lookup].failing_keys:
                    found.append((spec.target, "PARENT_FAILS", CODES["PARENT_FAILS"], parent_key))

            if found:
                res.failing_keys.add(t.key)
                for fld, code, detail, value in found:
                    res.issues.append(RowIssue(t.key, i, fld, code, detail, value))
                for fld, code in {(f[0], f[1]) for f in found}:
                    res.counts[(fld, code)] += 1
            else:
                res.clean += 1
        results[obj.name] = res
    return results
