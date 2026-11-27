"""Load Salesforce object descriptions (the JSON from `sf sobject describe`)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    """The mapping, a describe file or a CSV doesn't fit together. Nothing was checked."""


@dataclass
class Field:
    name: str
    type: str
    label: str = ""
    length: int = 0          # text fields
    digits: int = 0          # int fields
    precision: int = 0       # double, currency, percent
    scale: int = 0
    nillable: bool = True
    createable: bool = True
    defaulted_on_create: bool = False
    picklist_values: list[str] = field(default_factory=list)
    restricted_picklist: bool = False
    reference_to: list[str] = field(default_factory=list)
    external_id: bool = False

    @property
    def required(self) -> bool:
        """Salesforce rejects an insert that leaves this field empty."""
        return (
            self.createable
            and not self.nillable
            and not self.defaulted_on_create
            and self.type != "boolean"
        )


@dataclass
class Describe:
    name: str
    fields: dict[str, Field]

    def field(self, name: str) -> Field:
        try:
            return self.fields[name]
        except KeyError:
            raise ConfigError(f"{self.name} has no field {name!r} in its describe") from None


def parse_describe(data: dict) -> Describe:
    # Accept both the raw describe and the `sf ... --json` envelope around it.
    if "result" in data and isinstance(data["result"], dict):
        data = data["result"]
    if "name" not in data or "fields" not in data:
        raise ConfigError("describe JSON needs 'name' and 'fields'")
    fields = {}
    for f in data["fields"]:
        fields[f["name"]] = Field(
            name=f["name"],
            type=f.get("type", "string"),
            label=f.get("label", ""),
            length=f.get("length") or 0,
            digits=f.get("digits") or 0,
            precision=f.get("precision") or 0,
            scale=f.get("scale") or 0,
            nillable=f.get("nillable", True),
            createable=f.get("createable", True),
            defaulted_on_create=f.get("defaultedOnCreate", False),
            picklist_values=[
                p["value"] for p in f.get("picklistValues") or [] if p.get("active", True)
            ],
            restricted_picklist=f.get("restrictedPicklist", False),
            reference_to=list(f.get("referenceTo") or []),
            external_id=f.get("externalId", False),
        )
    return Describe(name=data["name"], fields=fields)


def load_describe(path: Path) -> Describe:
    try:
        return parse_describe(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise ConfigError(
            f"no describe file at {path}. Run `sfmc describe` or save "
            f"`sf sobject describe --json` output there."
        ) from None
