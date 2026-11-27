"""The count chain: the same records counted at every step from the source system to Salesforce.

Counts that agree end to end say nothing was lost on the way. Counts that don't agree say
where: the first step whose number differs from the one before it.

The tool measures two steps itself:

  @csv         records in the source CSV (records, not lines: a text field with line breaks
               spans several lines)
  @salesforce  records in the Salesforce export whose migration key is in the source

You supply the rest in a counts file, in pipeline order:

    stage,object,count
    member database,Contact,1204
    @csv,Contact,
    data cloud,Contact,1204
    @salesforce,Contact,

Without the two @ rows, your stages come first, then @csv, then @salesforce. Every count must
cover the same records at the same moment: same filter, no refresh in between.

Records on the exclusions list that are missing from Salesforce are added back at the
@salesforce step, so leaving them out on purpose doesn't break the chain.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .describe import ConfigError
from .mapping import Project, Source, read_csv

CSV, SALESFORCE = "@csv", "@salesforce"


@dataclass
class Stage:
    name: str
    count: int
    measured: bool
    excluded: int = 0   # excluded records missing here, added back for the comparison

    @property
    def compared(self) -> int:
        return self.count + self.excluded


@dataclass
class Chain:
    object: str
    stages: list[Stage] = field(default_factory=list)

    @property
    def first_break(self) -> int | None:
        """Index of the first stage whose count differs from the stage before it."""
        for i in range(1, len(self.stages)):
            if self.stages[i].compared != self.stages[i - 1].compared:
                return i
        return None

    @property
    def ok(self) -> bool:
        return self.first_break is None


def load_counts(path: Path, project: Project) -> dict[str, list[tuple[str, int | None]]]:
    src = read_csv(path, {"stage", "object", "count"})
    out: dict[str, list[tuple[str, int | None]]] = {}
    for i, row in enumerate(src.rows, start=2):
        stage, obj, raw = (row.get(c, "").strip() for c in ("stage", "object", "count"))
        if obj not in project.objects:
            raise ConfigError(f"{path} line {i}: {obj!r} isn't an object in the mapping")
        if not stage:
            raise ConfigError(f"{path} line {i}: no stage name")
        steps = out.setdefault(obj, [])
        if stage in (s for s, _ in steps):
            raise ConfigError(f"{path} line {i}: stage {stage!r} appears twice for {obj}")
        if stage in (CSV, SALESFORCE):
            steps.append((stage, None))
            continue
        try:
            steps.append((stage, int(raw.replace(",", ""))))
        except ValueError:
            raise ConfigError(f"{path} line {i}: count {raw!r} isn't a whole number") from None
    return out


def build_chains(
    project: Project,
    counts: dict[str, list[tuple[str, int | None]]],
    sources: dict[str, Source],
    targets: dict[str, Source],
    excluded_missing: dict[str, int],
) -> dict[str, Chain]:
    chains = {}
    for obj in project.objects.values():
        steps = list(counts.get(obj.name, []))
        names = [s for s, _ in steps]
        if CSV not in names:
            steps.append((CSV, None))
        if SALESFORCE not in names:
            steps.append((SALESFORCE, None))

        source_keys = {(r.get(obj.source_key) or "").strip() for r in sources[obj.name].rows} - {""}
        in_salesforce = sum(
            1 for r in targets[obj.name].rows
            if (r.get(obj.target_key) or "").strip() in source_keys
        )
        chain = Chain(obj.name)
        for name, count in steps:
            if name == CSV:
                chain.stages.append(Stage("source CSV", len(sources[obj.name].rows), True))
            elif name == SALESFORCE:
                chain.stages.append(Stage(
                    "Salesforce", in_salesforce, True, excluded_missing.get(obj.name, 0)
                ))
            else:
                chain.stages.append(Stage(name, count, False))
        chains[obj.name] = chain
    return chains
