"""The mapping file: which source CSV feeds which Salesforce object, field by field.

    {
      "describe_dir": "describe",
      "objects": {
        "Account": {
          "source": "legacy/organizations.csv",
          "key": {"source": "org_id", "target": "Legacy_Id__c"},
          "fields": {
            "Name": "org_name",
            "Type": {"column": "kind", "translate": {"C": "Customer", "P": "Partner"}},
            "Description": {"const": "Migrated from the legacy system"}
          }
        },
        "Contact": {
          "source": "legacy/people.csv",
          "key": {"source": "person_id", "target": "Legacy_Id__c"},
          "fields": {
            "LastName": "last_name",
            "Birthdate": {"column": "dob", "date_format": "%d/%m/%Y"},
            "AccountId": {"lookup": "Account", "column": "org_id"}
          }
        }
      }
    }

Paths are relative to the mapping file. A lookup names the parent object and the source
column holding the parent's *source key*; Salesforce ids never appear in a mapping.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

from .describe import ConfigError, Describe, load_describe
from .values import ValueIssue, is_blank, normalize


@dataclass
class FieldSpec:
    target: str
    column: str | None = None
    const: str | None = None
    lookup: str | None = None
    translate: dict[str, str] | None = None
    date_format: str | None = None


@dataclass
class ObjectSpec:
    name: str
    source: Path
    source_key: str
    target_key: str
    fields: list[FieldSpec]
    describe: Describe | None = None

    @property
    def lookups(self) -> list[FieldSpec]:
        return [f for f in self.fields if f.lookup]


@dataclass
class Project:
    path: Path
    objects: dict[str, ObjectSpec]  # parents before children


@dataclass
class Source:
    header: list[str]
    rows: list[dict[str, str]]


@dataclass
class Transformed:
    """One source row as Salesforce should end up holding it."""
    key: str
    values: dict[str, str | None] = field(default_factory=dict)   # field -> canonical value
    issues: list[tuple[str, str, str, str]] = field(default_factory=list)  # field, code, detail, raw

    @property
    def bad_fields(self) -> set[str]:
        return {i[0] for i in self.issues}


def load_project(path: str | Path) -> Project:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no mapping file at {path}") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}") from None
    base = path.parent
    describe_dir = base / data.get("describe_dir", "describe")
    raw_objects = data.get("objects") or {}
    if not raw_objects:
        raise ConfigError("the mapping has no objects")

    objects = {}
    for name, spec in raw_objects.items():
        for k in ("source", "key", "fields"):
            if k not in spec:
                raise ConfigError(f"{name}: missing {k!r}")
        key = spec["key"]
        fields = [_field_spec(name, target, s) for target, s in spec["fields"].items()]
        if not any(f.target == key["target"] for f in fields):
            fields.append(FieldSpec(target=key["target"], column=key["source"]))
        obj = ObjectSpec(
            name=name,
            source=base / spec["source"],
            source_key=key["source"],
            target_key=key["target"],
            fields=fields,
        )
        obj.describe = load_describe(describe_dir / f"{name}.json")
        objects[name] = obj

    for obj in objects.values():
        _check_against_describe(obj, objects)
    return Project(path=path, objects=_parents_first(objects))


def _field_spec(obj: str, target: str, s) -> FieldSpec:
    if isinstance(s, str):
        return FieldSpec(target=target, column=s)
    if not isinstance(s, dict):
        raise ConfigError(f"{obj}.{target}: expected a column name or an object")
    unknown = set(s) - {"column", "const", "lookup", "translate", "date_format"}
    if unknown:
        raise ConfigError(f"{obj}.{target}: unknown option(s) {sorted(unknown)}")
    if ("column" in s) == ("const" in s):
        raise ConfigError(f"{obj}.{target}: give exactly one of 'column' or 'const'")
    if "lookup" in s and "column" not in s:
        raise ConfigError(f"{obj}.{target}: a lookup needs the 'column' holding the parent key")
    return FieldSpec(
        target=target,
        column=s.get("column"),
        const=None if s.get("const") is None else str(s["const"]),
        lookup=s.get("lookup"),
        translate=s.get("translate"),
        date_format=s.get("date_format"),
    )


def _check_against_describe(obj: ObjectSpec, objects: dict[str, ObjectSpec]) -> None:
    d = obj.describe
    key_field = d.field(obj.target_key)
    if not key_field.external_id:
        raise ConfigError(
            f"{obj.name}.{obj.target_key} is the migration key but isn't an external ID field"
        )
    for f in obj.fields:
        sf_field = d.field(f.target)
        if not sf_field.createable:
            raise ConfigError(f"{obj.name}.{f.target} can't be set on insert (not createable)")
        if f.lookup:
            if f.lookup not in objects:
                raise ConfigError(f"{obj.name}.{f.target} looks up {f.lookup}, which isn't mapped")
            if sf_field.type != "reference" or f.lookup not in sf_field.reference_to:
                raise ConfigError(f"{obj.name}.{f.target} is not a lookup to {f.lookup}")


def _parents_first(objects: dict[str, ObjectSpec]) -> dict[str, ObjectSpec]:
    ordered: dict[str, ObjectSpec] = {}
    visiting: set[str] = set()

    def visit(name: str) -> None:
        if name in ordered:
            return
        if name in visiting:
            raise ConfigError(f"lookups between objects form a cycle at {name}")
        visiting.add(name)
        for f in objects[name].lookups:
            if f.lookup != name:  # a self-lookup doesn't affect load order
                visit(f.lookup)
        visiting.discard(name)
        ordered[name] = objects[name]

    for name in objects:
        visit(name)
    return ordered


def read_csv(path: Path, required_columns: set[str] = frozenset()) -> Source:
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = list(reader.fieldnames or [])
            rows = list(reader)
    except FileNotFoundError:
        raise ConfigError(f"no CSV at {path}") from None
    missing = required_columns - set(header)
    if missing:
        raise ConfigError(f"{path} is missing column(s): {', '.join(sorted(missing))}")
    return Source(header=header, rows=rows)


def read_sources(project: Project) -> dict[str, Source]:
    out = {}
    for obj in project.objects.values():
        cols = {obj.source_key} | {f.column for f in obj.fields if f.column}
        out[obj.name] = read_csv(obj.source, cols)
    return out


def transform(obj: ObjectSpec, row: dict[str, str]) -> Transformed:
    """Apply the mapping to one source row. Lookups keep the parent's source key."""
    t = Transformed(key=(row.get(obj.source_key) or "").strip())
    for f in obj.fields:
        raw = f.const if f.const is not None else row.get(f.column)
        if f.lookup:
            t.values[f.target] = None if is_blank(raw) else raw.strip()
            continue
        if f.translate is not None and not is_blank(raw):
            code = raw.strip()
            if code not in f.translate:
                t.issues.append((f.target, "UNMAPPED_CODE", "source code has no translation", raw))
                t.values[f.target] = code
                continue
            raw = f.translate[code]
        try:
            t.values[f.target] = normalize(raw, obj.describe.field(f.target), date_format=f.date_format)
        except ValueIssue as e:
            t.issues.append((f.target, e.code, e.detail, raw))
            t.values[f.target] = raw.strip()
    return t


def mapped_fields(path: str | Path) -> dict[str, set[str]]:
    """Objects and target fields a mapping names, read without needing describe files."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as e:
        raise ConfigError(f"can't read mapping {path}: {e}") from None
    return {
        name: set(spec.get("fields", {})) | {spec.get("key", {}).get("target", "")} - {""}
        for name, spec in (data.get("objects") or {}).items()
    }
