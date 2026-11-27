"""The only part that talks to Salesforce, through the `sf` CLI. Both commands only read.

`describe` saves each object's describe for `simulate`. `export` pulls every record that
carries a migration key, with the mapped fields, for `reconcile`.

A describe shows what the *running user* can see. If that user lacks field-level read
access, the field is simply absent: no error, just a smaller object. `describe` warns when
a field the mapping needs is missing, because that's far more often a permission than a
field that doesn't exist.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .describe import ConfigError, parse_describe
from .mapping import Project


def _sf(args: list[str]) -> dict:
    if not shutil.which("sf"):
        raise ConfigError("the Salesforce CLI (`sf`) isn't installed or isn't on PATH")
    p = subprocess.run(["sf", *args, "--json"], capture_output=True, text=True)
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise ConfigError(f"`sf {args[0]} {args[1]}` failed: {p.stderr.strip() or p.stdout.strip()}") from None
    if data.get("status", 0) != 0:
        raise ConfigError(f"`sf {args[0]} {args[1]}` failed: {data.get('message', 'unknown error')}")
    return data


def describe(org: str, objects: list[str], out: Path, wanted: dict[str, set[str]] | None = None) -> list[str]:
    """Save `<Object>.json` for each object. Returns warnings about fields that aren't visible."""
    out.mkdir(parents=True, exist_ok=True)
    warnings = []
    for name in objects:
        data = _sf(["sobject", "describe", "--sobject", name, "--target-org", org])
        result = data["result"]
        (out / f"{name}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        visible = set(parse_describe(result).fields)
        for f in sorted((wanted or {}).get(name, set()) - visible):
            warnings.append(
                f"{name}.{f} isn't in the describe. If the field exists, the user running this "
                f"probably can't read it (field-level security)."
            )
    return warnings


def export(org: str, project: Project, out: Path, wait_minutes: int = 30) -> list[Path]:
    """Bulk-export each mapped object's migrated records to `<Object>.csv`."""
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for obj in project.objects.values():
        cols = ["Id"] + sorted({f.target for f in obj.fields})
        soql = f"SELECT {', '.join(cols)} FROM {obj.name} WHERE {obj.target_key} != null"
        path = out / f"{obj.name}.csv"
        _sf([
            "data", "export", "bulk", "--query", soql, "--output-file", str(path),
            "--result-format", "csv", "--target-org", org, "--wait", str(wait_minutes),
        ])
        written.append(path)
    return written
