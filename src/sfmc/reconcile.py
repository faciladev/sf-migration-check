"""After the load: does Salesforce hold what the source said it should?

Inputs are the source CSVs and an export of each target object (`<Object>.csv`, with the
`Id` column and every mapped field). Records are matched by the migration key, never by
Salesforce id. A lookup is checked by following the exported id to the parent record and
comparing that parent's migration key with the one in the source.

Four checks, from cheapest to most detailed:

  counts         every source record is in Salesforce once, and nothing else is
  relationships  every lookup points at the parent the source says it should
  fill and sums  per field, how many matched records have a value, and the total of every
                 number field. Run on every matched record, so a dropped column or a
                 rounding problem shows up even when field checks are sampled.
  field values   value by value, on all matched records or a random sample
"""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from .describe import ConfigError
from .exclusions import Exclusions
from .mapping import Project, Source, transform
from .values import DECIMAL_TYPES, ValueIssue, normalize

NUMBER_TYPES = DECIMAL_TYPES | {"int"}


@dataclass
class Diff:
    key: str
    field: str
    kind: str          # DIFFERENT, TRUNCATED, MISSING_VALUE, UNEXPECTED_VALUE, WRONG_PARENT, OUTSIDE_PARENT
    expected: str | None
    actual: str | None


@dataclass
class FieldTotals:
    field: str
    source_filled: int
    target_filled: int
    source_sum: Decimal | None = None
    target_sum: Decimal | None = None

    @property
    def ok(self) -> bool:
        return self.source_filled == self.target_filled and self.source_sum == self.target_sum


@dataclass
class ObjectRecon:
    name: str
    source_records: int = 0
    target_records: int = 0
    matched: int = 0
    missing: list[str] = field(default_factory=list)        # in source, not in Salesforce, not excluded
    excluded: dict[str, str] = field(default_factory=dict)  # excluded and absent: key -> reason
    excluded_but_loaded: list[str] = field(default_factory=list)
    unknown_exclusions: list[str] = field(default_factory=list)  # excluded keys not in the source
    extra: list[str] = field(default_factory=list)          # in Salesforce, not in source
    duplicate_source_keys: list[str] = field(default_factory=list)
    duplicate_target_keys: list[str] = field(default_factory=list)
    totals: list[FieldTotals] = field(default_factory=list)
    relationships: dict[str, Counter] = field(default_factory=dict)  # lookup -> ok/wrong/outside
    compared_records: int = 0
    compared_values: int = 0
    skipped_values: int = 0    # source value was itself invalid, so there's nothing to expect
    diffs: list[Diff] = field(default_factory=list)

    def ok(self, allow_extra: bool = False) -> bool:
        return (
            not self.missing
            and not self.excluded_but_loaded
            and (allow_extra or not self.extra)
            and not self.duplicate_source_keys
            and not self.duplicate_target_keys
            and all(t.ok for t in self.totals)
            and not self.diffs
            and all(not (c["wrong"] or c["outside"]) for c in self.relationships.values())
        )


def reconcile(
    project: Project,
    sources: dict[str, Source],
    targets: dict[str, Source],
    *,
    sample: int | None = None,
    seed: int = 0,
    exclusions: Exclusions | None = None,
) -> dict[str, ObjectRecon]:
    exclusions = exclusions or Exclusions()
    for obj in project.objects.values():
        need = {"Id"} | {f.target for f in obj.fields}
        missing = need - set(targets[obj.name].header)
        if missing:
            raise ConfigError(
                f"the {obj.name} export is missing column(s): {', '.join(sorted(missing))}"
            )

    # Salesforce id (first 15 characters) -> migration key, per object, for following lookups.
    id_to_key = {
        name: {
            r["Id"].strip()[:15]: (r.get(o.target_key) or "").strip()
            for r in targets[name].rows if r.get("Id")
        }
        for name, o in project.objects.items()
    }

    rng = random.Random(seed)
    results = {}
    for obj in project.objects.values():
        res = ObjectRecon(name=obj.name)
        src_rows, tgt_rows = sources[obj.name].rows, targets[obj.name].rows
        res.source_records, res.target_records = len(src_rows), len(tgt_rows)

        src_counts = Counter((r.get(obj.source_key) or "").strip() for r in src_rows)
        tgt_counts = Counter((r.get(obj.target_key) or "").strip() for r in tgt_rows)
        res.duplicate_source_keys = sorted(k for k, n in src_counts.items() if k and n > 1)
        res.duplicate_target_keys = sorted(k for k, n in tgt_counts.items() if k and n > 1)

        expected = {}
        for r in src_rows:
            t = transform(obj, r)
            if t.key and src_counts[t.key] == 1:
                expected[t.key] = t
        actual = {
            (r.get(obj.target_key) or "").strip(): r
            for r in tgt_rows
            if tgt_counts[(r.get(obj.target_key) or "").strip()] == 1
        }

        # A key loaded twice is reported under duplicate_target_keys, not as missing.
        reasons = exclusions.keys(obj.name)
        res.missing = sorted(k for k in expected if tgt_counts[k] == 0 and k not in reasons)
        res.excluded = {k: reasons[k] for k in sorted(reasons) if src_counts[k] and tgt_counts[k] == 0}
        res.excluded_but_loaded = sorted(k for k in reasons if src_counts[k] and tgt_counts[k])
        res.unknown_exclusions = sorted(k for k in reasons if not src_counts[k])
        res.extra = sorted(k for k in actual if k and k not in expected and src_counts[k] == 0)
        # A target record with a blank key came from somewhere other than the migration.
        res.extra += ["(blank key)"] * tgt_counts.get("", 0)
        matched = sorted(k for k in expected if k in actual and k not in reasons)
        res.matched = len(matched)

        checked = set(matched)
        if sample is not None and sample < len(matched):
            checked = set(rng.sample(matched, sample))
        res.compared_records = len(checked)

        totals = {
            f.target: FieldTotals(f.target, 0, 0)
            for f in obj.fields if f.target != obj.target_key
        }
        for f in obj.fields:
            if not f.lookup and obj.describe.field(f.target).type in NUMBER_TYPES:
                totals[f.target].source_sum = Decimal(0)
                totals[f.target].target_sum = Decimal(0)
        res.relationships = {f.target: Counter(ok=0, wrong=0, outside=0) for f in obj.lookups}

        for key in matched:
            t, row = expected[key], actual[key]
            for spec in obj.fields:
                if spec.target == obj.target_key:
                    continue
                want = t.values.get(spec.target)
                raw = row.get(spec.target)
                outside = False
                if spec.lookup:
                    tid = (raw or "").strip()[:15]
                    got = id_to_key[spec.lookup].get(tid) if tid else None
                    outside = bool(tid) and got is None
                else:
                    try:
                        got = normalize(raw, obj.describe.field(spec.target))
                    except ValueIssue:
                        got = (raw or "").strip() or None

                tot = totals.get(spec.target)
                if tot and spec.target not in t.bad_fields:
                    tot.source_filled += want is not None and want != "false"
                    tot.target_filled += (got is not None or outside) and got != "false"
                    if tot.source_sum is not None:
                        tot.source_sum += _number(want)
                        tot.target_sum += _number(got)

                if spec.lookup:
                    rel = res.relationships[spec.target]
                    if outside:
                        rel["outside"] += 1
                    elif want == got:
                        rel["ok"] += 1
                    else:
                        rel["wrong"] += 1

                if key not in checked:
                    continue
                if spec.target in t.bad_fields:
                    res.skipped_values += 1
                    continue
                res.compared_values += 1
                if outside:
                    res.diffs.append(Diff(key, spec.target, "OUTSIDE_PARENT", want, raw))
                elif want != got:
                    res.diffs.append(Diff(key, spec.target, _kind(spec.lookup, want, got), want, got))

        res.totals = list(totals.values())
        results[obj.name] = res
    return results


def _number(value: str | None) -> Decimal:
    try:
        return Decimal(value) if value is not None else Decimal(0)
    except ArithmeticError:
        return Decimal(0)  # an unparseable value already shows up as a field difference


def _kind(is_lookup, want, got) -> str:
    if is_lookup:
        return "WRONG_PARENT"
    if got is None:
        return "MISSING_VALUE"
    if want is None:
        return "UNEXPECTED_VALUE"
    if len(got) < len(want) and want.startswith(got):
        return "TRUNCATED"
    return "DIFFERENT"
