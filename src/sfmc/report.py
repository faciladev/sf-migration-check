"""Write results as a Markdown summary, a CSV of details, and a few lines for the terminal.

By default no data value is written anywhere: only keys, field names and issue codes. A
migration source usually holds personal data, and a report gets emailed around. Pass
`show_values=True` (`--show-values`) for a working copy that includes them.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

from .chain import Chain
from .reconcile import ObjectRecon
from .simulate import CODES, ObjectSim


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ---------------------------------------------------------------- simulate

def simulate_summary(results: dict[str, ObjectSim]) -> str:
    lines = []
    for r in results.values():
        mark = "ok  " if r.ok else "FAIL"
        line = f"{mark} {r.name}: {r.clean} of {r.total - r.excluded} records would insert cleanly"
        if r.excluded:
            line += f" ({r.excluded} excluded on purpose)"
        lines.append(line)
    return "\n".join(lines)


def write_simulate(results: dict[str, ObjectSim], out: Path, *, show_values: bool = False) -> None:
    out.mkdir(parents=True, exist_ok=True)
    md = [f"# Load simulation\n\n{_stamp()}. Nothing was written to Salesforce.\n"]
    md.append("| Object | Source records | Excluded | Would insert | Would fail |")
    md.append("| --- | ---: | ---: | ---: | ---: |")
    for r in results.values():
        fail = r.total - r.excluded - r.clean
        md.append(f"| {r.name} | {r.total:,} | {r.excluded:,} | {r.clean:,} | {fail:,} |")
    for r in results.values():
        if not r.counts:
            continue
        md.append(f"\n## {r.name}\n")
        md.append("A record with several problems is counted once under each.\n")
        md.append("| Field | Problem | Records | Meaning |")
        md.append("| --- | --- | ---: | --- |")
        for (fld, code), n in sorted(r.counts.items(), key=lambda x: (-x[1], x[0])):
            md.append(f"| `{fld}` | {code} | {n:,} | {CODES.get(code, '')} |")
    md.append("\nEvery record and problem is listed in `simulate-issues.csv`.")
    (out / "simulate.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    with (out / "simulate-issues.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["object", "key", "source_row", "field", "code", "detail"]
                   + (["value"] if show_values else []))
        for r in results.values():
            for i in r.issues:
                w.writerow([r.name, i.key, i.row, i.field, i.code, i.detail]
                           + ([i.value] if show_values else []))


# ---------------------------------------------------------------- reconcile

def _split_missing(r: ObjectRecon, predicted: dict[str, set[str]] | None) -> tuple[list[str], list[str]]:
    """Missing records the load simulation predicted would fail, and the rest."""
    expected = (predicted or {}).get(r.name, set())
    return [k for k in r.missing if k in expected], [k for k in r.missing if k not in expected]


def reconcile_summary(
    results: dict[str, ObjectRecon], allow_extra: bool = False,
    predicted: dict[str, set[str]] | None = None,
    chains: dict[str, Chain] | None = None,
) -> str:
    lines = []
    for r in results.values():
        chain = (chains or {}).get(r.name)
        good = r.ok(allow_extra) and (chain is None or chain.ok)
        mark = "ok  " if good else "FAIL"
        bits = [f"{r.matched} of {r.source_records} matched"]
        if chain is not None and not chain.ok:
            i = chain.first_break
            bits.append(f"count chain breaks at {chain.stages[i].name}")
        if r.excluded:
            bits.append(f"{len(r.excluded)} excluded")
        if r.excluded_but_loaded:
            bits.append(f"{len(r.excluded_but_loaded)} excluded but loaded")
        if r.missing:
            explained, unexplained = _split_missing(r, predicted)
            bits.append(f"{len(r.missing)} missing ({len(unexplained)} not predicted by simulate)"
                        if predicted is not None else f"{len(r.missing)} missing")
        if r.extra:
            bits.append(f"{len(r.extra)} extra")
        if r.diffs:
            bits.append(f"{len(r.diffs)} value differences")
        bad_totals = [t.field for t in r.totals if not t.ok]
        if bad_totals:
            bits.append(f"totals differ on {', '.join(bad_totals)}")
        lines.append(f"{mark} {r.name}: " + ", ".join(bits))
    return "\n".join(lines)


def write_reconcile(
    results: dict[str, ObjectRecon], out: Path, *,
    allow_extra: bool = False, sample: int | None = None, show_values: bool = False,
    predicted: dict[str, set[str]] | None = None,
    chains: dict[str, Chain] | None = None,
) -> None:
    chains = chains or {}
    out.mkdir(parents=True, exist_ok=True)
    md = [f"# Reconciliation\n\n{_stamp()}. Read-only: compares exports, writes nothing to Salesforce.\n"]
    md.append("| Object | Source | Salesforce | Matched | Excluded | Missing | Extra | Duplicate keys | Result |")
    md.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for r in results.values():
        dups = len(r.duplicate_source_keys) + len(r.duplicate_target_keys)
        good = r.ok(allow_extra) and (r.name not in chains or chains[r.name].ok)
        md.append(
            f"| {r.name} | {r.source_records:,} | {r.target_records:,} | {r.matched:,} | "
            f"{len(r.excluded):,} | {len(r.missing):,} | {len(r.extra):,} | {dups:,} | "
            f"{'pass' if good else '**fail**'} |"
        )
    if allow_extra:
        md.append("\nRecords in Salesforce that the migration didn't create are allowed (`--allow-extra`).")

    for r in results.values():
        md.append(f"\n## {r.name}\n")
        if r.name in chains:
            md += _chain_table(chains[r.name])
        if r.excluded_but_loaded:
            md.append(
                f"**On the exclusions list but in Salesforce ({len(r.excluded_but_loaded)}):** "
                f"{_keys(r.excluded_but_loaded)}. Either the decision changed and the list "
                f"is out of date, or the load ignored it.\n"
            )
        if r.unknown_exclusions:
            md.append(
                f"On the exclusions list but not in the source ({len(r.unknown_exclusions)}): "
                f"{_keys(r.unknown_exclusions)}. Check these keys for typos.\n"
            )
        if r.excluded:
            by_reason: dict[str, list[str]] = {}
            for k, reason in r.excluded.items():
                by_reason.setdefault(reason, []).append(k)
            md.append(f"Left out on purpose ({len(r.excluded)}):\n")
            md.append("| Reason | Records | Keys |")
            md.append("| --- | ---: | --- |")
            for reason, keys in sorted(by_reason.items(), key=lambda x: -len(x[1])):
                md.append(f"| {reason.replace('|', '/')} | {len(keys):,} | {_keys(keys, 5)} |")
            md.append("")
        if r.missing and predicted is not None:
            explained, unexplained = _split_missing(r, predicted)
            if unexplained:
                md.append(f"**Missing from Salesforce, not explained ({len(unexplained)}):** {_keys(unexplained)}\n")
            if explained:
                md.append(
                    f"Missing because the load simulation says they would fail ({len(explained)}): "
                    f"{_keys(explained)}. Fix them in the source, or add them to the exclusions list "
                    f"with the reason they're left out.\n"
                )
        elif r.missing:
            md.append(f"**Missing from Salesforce ({len(r.missing)}):** {_keys(r.missing)}\n")
        if r.extra:
            md.append(f"**In Salesforce but not in the source ({len(r.extra)}):** {_keys(r.extra)}\n")
        if r.duplicate_source_keys:
            md.append(f"**Key on several source records** (not compared): {_keys(r.duplicate_source_keys)}\n")
        if r.duplicate_target_keys:
            md.append(f"**Key on several Salesforce records:** {_keys(r.duplicate_target_keys)}\n")

        if r.relationships:
            md.append("| Lookup | Right parent | Wrong parent | Parent outside the migration |")
            md.append("| --- | ---: | ---: | ---: |")
            for fld, c in r.relationships.items():
                md.append(f"| `{fld}` | {c['ok']:,} | {c['wrong']:,} | {c['outside']:,} |")
            md.append("")

        md.append(f"Field totals over all {r.matched:,} matched records:\n")
        md.append("| Field | Filled in source | Filled in Salesforce | Source sum | Salesforce sum | |")
        md.append("| --- | ---: | ---: | ---: | ---: | --- |")
        for t in r.totals:
            ss = "" if t.source_sum is None else f"{t.source_sum:,}"
            ts = "" if t.target_sum is None else f"{t.target_sum:,}"
            md.append(
                f"| `{t.field}` | {t.source_filled:,} | {t.target_filled:,} | {ss} | {ts} | "
                f"{'' if t.ok else '**differs**'} |"
            )

        scope = "every matched record" if sample is None or r.compared_records == r.matched \
            else f"a random sample of {r.compared_records:,}"
        md.append(
            f"\nField values compared on {scope}: {r.compared_values:,} values, "
            f"{len(r.diffs):,} different."
        )
        if r.skipped_values:
            md.append(
                f" {r.skipped_values:,} skipped because the source value was itself invalid "
                f"(run `sfmc simulate` to see them)."
            )
        if r.diffs:
            kinds: dict[tuple[str, str], int] = {}
            for d in r.diffs:
                kinds[(d.field, d.kind)] = kinds.get((d.field, d.kind), 0) + 1
            md.append("\n| Field | Difference | Records |")
            md.append("| --- | --- | ---: |")
            for (fld, kind), n in sorted(kinds.items(), key=lambda x: (-x[1], x[0])):
                md.append(f"| `{fld}` | {kind} | {n:,} |")
    md.append("\nEach difference is listed in `reconcile-diffs.csv`.")
    (out / "reconcile.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    with (out / "reconcile-diffs.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["object", "key", "field", "difference"]
                   + (["expected", "actual"] if show_values else []))
        for r in results.values():
            explained = set(_split_missing(r, predicted)[0])
            for k in r.missing:
                kind = "MISSING_RECORD_PREDICTED" if k in explained else "MISSING_RECORD"
                w.writerow([r.name, k, "", kind] + (["", ""] if show_values else []))
            for k in r.extra:
                w.writerow([r.name, k, "", "EXTRA_RECORD"] + (["", ""] if show_values else []))
            for k in r.excluded_but_loaded:
                w.writerow([r.name, k, "", "EXCLUDED_BUT_LOADED"] + (["", ""] if show_values else []))
            for d in r.diffs:
                w.writerow([r.name, d.key, d.field, d.kind]
                           + ([d.expected, d.actual] if show_values else []))


def _chain_table(chain: Chain) -> list[str]:
    lines = ["Count chain, step by step:\n", "| Step | Records | |", "| --- | ---: | --- |"]
    for i, s in enumerate(chain.stages):
        count = f"{s.count:,}" + (f" + {s.excluded:,} excluded" if s.excluded else "")
        source = "measured" if s.measured else "reported"
        prev = chain.stages[i - 1] if i else None
        note = f"**differs from {prev.name}**" if prev and s.compared != prev.compared else ""
        lines.append(f"| {s.name} ({source}) | {count} | {note} |")
    lines.append("")
    return lines


def _keys(keys: list[str], limit: int = 20) -> str:
    shown = ", ".join(f"`{k}`" for k in keys[:limit])
    return shown + (f" and {len(keys) - limit} more" if len(keys) > limit else "")
