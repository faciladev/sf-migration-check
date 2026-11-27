"""A sheet for a person to check a few records by hand, against the source system itself.

Every automated check can pass on a migration that attached records to the wrong parent. If
the extract joined a child table on the wrong column, the source CSV, the counts and
Salesforce all agree with each other, and all of them are wrong. Only someone looking at
the source system's own screens notices that these order lines belong to a different order.

So the sheet lists, for a random sample of records, every mapped field and every child record
Salesforce links to each one, side by side with the extract. The checker opens each record in
the source system and in Salesforce and fills in the last two columns.

The sheet necessarily holds real data values. Treat it like the source data.
"""
from __future__ import annotations

import csv
import random
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .describe import ConfigError
from .mapping import Project, Source, transform
from .values import ValueIssue, normalize

COLUMNS = [
    "check_no", "object", "key", "relation", "field", "extract_value", "salesforce_value",
    "auto_match", "matches_source_system", "notes",
]


@dataclass
class HandCheck:
    object: str
    seed: int
    keys: list[str]
    rows: list[dict[str, str]]


def hand_check(
    project: Project,
    sources: dict[str, Source],
    targets: dict[str, Source],
    *,
    object_name: str | None = None,
    size: int = 5,
    seed: int = 0,
) -> HandCheck:
    root = object_name or next(iter(project.objects))
    if root not in project.objects:
        raise ConfigError(f"{root!r} isn't an object in the mapping")

    id_to_key = {
        name: {
            r["Id"].strip()[:15]: (r.get(o.target_key) or "").strip()
            for r in targets[name].rows if r.get("Id")
        }
        for name, o in project.objects.items()
    }
    raw_by_key = {
        name: {(r.get(o.source_key) or "").strip(): r for r in sources[name].rows}
        for name, o in project.objects.items()
    }
    tgt_by_key = {
        name: {(r.get(o.target_key) or "").strip(): r for r in targets[name].rows}
        for name, o in project.objects.items()
    }

    obj = project.objects[root]
    candidates = sorted(k for k in raw_by_key[root] if k and k in tgt_by_key[root])
    if not candidates:
        raise ConfigError(f"no {root} record is in both the source and the export")
    keys = random.Random(seed).sample(candidates, min(size, len(candidates)))

    # Children: every mapped object with a lookup to the sampled object.
    children = [
        (child, spec) for child in project.objects.values()
        for spec in child.lookups if spec.lookup == root and child.name != root
    ]
    src_children: dict[tuple[str, str], dict[str, list[str]]] = {}
    sf_children: dict[tuple[str, str], dict[str, list[str]]] = {}
    for child, spec in children:
        by_src, by_sf = defaultdict(list), defaultdict(list)
        for k, r in raw_by_key[child.name].items():
            parent = (r.get(spec.column) or "").strip()
            if k and parent:
                by_src[parent].append(k)
        for k, r in tgt_by_key[child.name].items():
            parent = id_to_key[root].get((r.get(spec.target) or "").strip()[:15])
            if k and parent:
                by_sf[parent].append(k)
        src_children[(child.name, spec.target)] = by_src
        sf_children[(child.name, spec.target)] = by_sf

    rows: list[dict[str, str]] = []
    for n, key in enumerate(keys, start=1):
        rows += _record_rows(n, project, obj.name, key, "sampled record",
                             raw_by_key, tgt_by_key, id_to_key)
        for child, spec in children:
            in_src = set(src_children[(child.name, spec.target)].get(key, []))
            in_sf = set(sf_children[(child.name, spec.target)].get(key, []))
            relation = f"{child.name} under {key} via {spec.target}"
            for ck in sorted(in_src | in_sf):
                if ck in in_src and ck in in_sf:
                    rows += _record_rows(n, project, child.name, ck, relation,
                                         raw_by_key, tgt_by_key, id_to_key)
                else:
                    rows.append(_row(
                        n, child.name, ck, relation, "(record)",
                        "linked here" if ck in in_src else "not linked here",
                        "linked here" if ck in in_sf else "not linked here",
                        False,
                    ))
    return HandCheck(object=root, seed=seed, keys=keys, rows=rows)


def _record_rows(n, project, name, key, relation, raw_by_key, tgt_by_key, id_to_key):
    obj = project.objects[name]
    raw, tgt = raw_by_key[name][key], tgt_by_key[name][key]
    expected = transform(obj, raw)
    out = []
    for spec in obj.fields:
        if spec.const is not None:
            source_shown = f"(constant) {spec.const}"
        else:
            source_shown = (raw.get(spec.column) or "").strip()
        sf_raw = (tgt.get(spec.target) or "").strip()
        if spec.lookup:
            parent = id_to_key[spec.lookup].get(sf_raw[:15]) if sf_raw else ""
            sf_shown = f"{parent} ({sf_raw})" if parent else sf_raw
            match = (parent or None) == expected.values.get(spec.target)
        else:
            sf_shown = sf_raw
            try:
                got = normalize(sf_raw, obj.describe.field(spec.target))
            except ValueIssue:
                got = sf_raw or None
            match = spec.target not in expected.bad_fields and got == expected.values.get(spec.target)
        out.append(_row(n, name, key, relation, spec.target, source_shown, sf_shown, match))
    return out


def _row(n, obj, key, relation, fld, extract_value, sf_value, match) -> dict[str, str]:
    return {
        "check_no": str(n), "object": obj, "key": key, "relation": relation, "field": fld,
        "extract_value": extract_value, "salesforce_value": sf_value,
        "auto_match": "yes" if match else "NO",
        "matches_source_system": "", "notes": "",
    }


def write_hand_check(hc: HandCheck, out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    sheet = out / "hand-check.csv"
    with sheet.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(hc.rows)
    guide = out / "hand-check.md"
    guide.write_text(
        f"# Hand check: {len(hc.keys)} {hc.object} records\n\n"
        f"Sample drawn with seed {hc.seed}. Run `sfmc handcheck` with `--seed {hc.seed}` to get "
        f"the same records again, or a different seed for a new round.\n\n"
        f"Records: {', '.join(f'`{k}`' for k in hc.keys)}\n\n"
        "## What to do\n\n"
        "For each record, open it **in the source system itself**, not in the extract, and in "
        "Salesforce. Then, row by row in `hand-check.csv`:\n\n"
        "1. Does the Salesforce value match what the source system shows? Write `yes` or `no` "
        "in `matches_source_system`, and what you saw in `notes` when it's `no`.\n"
        "2. For each child record listed under a sampled record: does it really belong to "
        "that record in the source system?\n"
        "3. Is anything in the source system missing from the list, such as a child record the "
        "sheet doesn't show? Add a row for it.\n\n"
        "`auto_match` compares Salesforce with the extract. A `yes` there doesn't mean the row "
        "is right: if the extract itself joined records to the wrong parent, the extract and "
        "Salesforce agree and are both wrong. That is what this check is for.\n\n"
        "**The sheet holds real data. Keep it where the source data is kept, and delete it "
        "when the check is recorded.**\n",
        encoding="utf-8",
    )
    return sheet, guide
