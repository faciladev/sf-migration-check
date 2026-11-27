"""sfmc: check a Salesforce data migration before and after the load.

  sfmc describe  --mapping M --org ALIAS          save describe files the other commands read
  sfmc simulate  --mapping M                      which records would fail, before loading
  sfmc export    --mapping M --org ALIAS          pull the migrated records after loading
  sfmc reconcile --mapping M --target-dir DIR     compare Salesforce with the source
  sfmc handcheck --mapping M --target-dir DIR     a sample sheet for a person to check by hand

Exit codes: 0 all checks pass, 1 problems found, 2 the inputs don't fit together.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .describe import ConfigError
from .exclusions import load_exclusions
from .mapping import load_project, mapped_fields, read_csv, read_sources


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sfmc", description=__doc__.split("\n")[0])
    p.add_argument("--version", action="version", version=f"sfmc {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, out_default):
        sp.add_argument("--mapping", "-m", required=True, type=Path, help="mapping JSON file")
        sp.add_argument("--out", "-o", type=Path, default=Path(out_default), help=f"output folder (default {out_default})")

    d = sub.add_parser("describe", help="save describe files from an org (read-only)")
    d.add_argument("--mapping", "-m", required=True, type=Path)
    d.add_argument("--org", required=True, help="sf CLI alias or username")
    d.add_argument("--out", "-o", type=Path, help="folder (default: the mapping's describe_dir)")

    s = sub.add_parser("simulate", help="find the records Salesforce would refuse")
    common(s, "sfmc-report")
    s.add_argument("--show-values", action="store_true", help="include data values in the CSV")
    s.add_argument("--exclusions", type=Path, help="CSV of records left out on purpose (object,key,reason)")

    e = sub.add_parser("export", help="export migrated records from an org (read-only)")
    e.add_argument("--mapping", "-m", required=True, type=Path)
    e.add_argument("--org", required=True)
    e.add_argument("--out", "-o", type=Path, default=Path("target"))

    r = sub.add_parser("reconcile", help="compare what Salesforce holds with the source")
    common(r, "sfmc-report")
    r.add_argument("--target-dir", "-t", required=True, type=Path, help="folder of <Object>.csv exports")
    r.add_argument("--sample", type=int, help="compare field values on N random records per object")
    r.add_argument("--seed", type=int, default=0, help="random seed for --sample (default 0)")
    r.add_argument("--allow-extra", action="store_true",
                   help="don't fail on Salesforce records the migration didn't create")
    r.add_argument("--show-values", action="store_true", help="include data values in the CSV")
    r.add_argument("--exclusions", type=Path, help="CSV of records left out on purpose (object,key,reason)")
    r.add_argument("--counts", type=Path,
                   help="CSV of counts reported at other steps (stage,object,count), for the count chain")

    h = sub.add_parser("handcheck", help="write a sample of records for a person to check by hand")
    common(h, "sfmc-report")
    h.add_argument("--target-dir", "-t", required=True, type=Path, help="folder of <Object>.csv exports")
    h.add_argument("--object", help="object to sample (default: the first parent in the mapping)")
    h.add_argument("--size", type=int, default=5, help="records to sample (default 5)")
    h.add_argument("--seed", type=int, help="random seed; give the same one to get the same records")

    args = p.parse_args(argv)
    try:
        return _run(args)
    except ConfigError as exc:
        print(f"sfmc: {exc}", file=sys.stderr)
        return 2


def _run(args) -> int:
    if args.command == "describe":
        from .salesforce import describe

        wanted = mapped_fields(args.mapping)
        out = args.out
        if out is None:
            raw = json.loads(args.mapping.read_text(encoding="utf-8"))
            out = args.mapping.parent / raw.get("describe_dir", "describe")
        for w in describe(args.org, list(wanted), out, wanted):
            print(f"warning: {w}", file=sys.stderr)
        print(f"saved {len(wanted)} describe file(s) to {out}")
        return 0

    project = load_project(args.mapping)

    if args.command == "export":
        from .salesforce import export

        for path in export(args.org, project, args.out):
            print(f"wrote {path}")
        return 0

    sources = read_sources(project)

    exclusions = load_exclusions(getattr(args, "exclusions", None), project)

    if args.command == "simulate":
        from .report import simulate_summary, write_simulate
        from .simulate import simulate

        results = simulate(project, sources, exclusions)
        write_simulate(results, args.out, show_values=args.show_values)
        print(simulate_summary(results))
        print(f"report: {args.out / 'simulate.md'}")
        return 0 if all(r.ok for r in results.values()) else 1

    if args.command == "reconcile":
        from .reconcile import reconcile
        from .report import reconcile_summary, write_reconcile

        if args.sample is not None and args.sample < 1:
            raise ConfigError("--sample must be at least 1")
        from .chain import build_chains, load_counts
        from .simulate import simulate

        targets = _targets(args.target_dir, project)
        results = reconcile(project, sources, targets, sample=args.sample, seed=args.seed,
                            exclusions=exclusions)
        predicted = {n: r.failing_keys for n, r in simulate(project, sources, exclusions).items()}
        chains = None
        if args.counts:
            chains = build_chains(project, load_counts(args.counts, project), sources, targets,
                                  {n: len(r.excluded) for n, r in results.items()})
        write_reconcile(results, args.out, allow_extra=args.allow_extra, sample=args.sample,
                        show_values=args.show_values, predicted=predicted, chains=chains)
        print(reconcile_summary(results, args.allow_extra, predicted, chains))
        print(f"report: {args.out / 'reconcile.md'}")
        ok = all(r.ok(args.allow_extra) for r in results.values())
        ok = ok and all(c.ok for c in (chains or {}).values())
        return 0 if ok else 1

    if args.command == "handcheck":
        import random

        from .handcheck import hand_check, write_hand_check

        if args.size < 1:
            raise ConfigError("--size must be at least 1")
        seed = args.seed if args.seed is not None else random.SystemRandom().randrange(1, 10**6)
        hc = hand_check(project, sources, _targets(args.target_dir, project),
                        object_name=args.object, size=args.size, seed=seed)
        sheet, guide = write_hand_check(hc, args.out)
        print(f"{len(hc.keys)} {hc.object} records sampled (seed {seed}), {len(hc.rows)} rows to check")
        print(f"sheet: {sheet}")
        print(f"instructions: {guide}")
        print("The sheet holds real data values. Keep it with the source data.")
        return 0

    raise AssertionError(args.command)


def _targets(target_dir: Path, project) -> dict:
    return {name: read_csv(target_dir / f"{name}.csv") for name in project.objects}
