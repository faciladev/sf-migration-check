# sf-migration-check

Two checks I want on every Salesforce data migration:

1. **Before the load:** which records will Salesforce refuse, and why? Run it on the source
   and the mapping, as often as you like. Nothing touches Salesforce.
2. **After the load:** does Salesforce hold what the source says it should? Every record,
   every lookup, every field. Records are matched on the migration key, never on Salesforce
   ids.

I built the first version of these checks while moving about 9,000 member profiles from a
legacy database into Salesforce. The pilot's first simulated load inserted 0 of 493 records
cleanly. Working through the reasons got it to 493 of 493 before anything was written to
production. This repo is a clean rewrite of the same approach for any org, with no client
code or data in it.

## Try it on the example

Python 3.10 or later. No dependencies.

```
git clone https://github.com/faciladev/sf-migration-check && cd sf-migration-check
pip install .

sfmc simulate  -m examples/mapping.json
sfmc reconcile -m examples/mapping.json -t examples/target
```

```
FAIL Account: 8 of 10 records would insert cleanly
FAIL Contact: 19 of 28 records would insert cleanly

FAIL Account: 8 of 10 matched, 2 missing (0 not predicted by simulate), 1 value differences, totals differ on AnnualRevenue
FAIL Contact: 18 of 28 matched, 8 missing (1 not predicted by simulate), 1 extra, 4 value differences, totals differ on Dues_Paid__c
```

The example is a made-up membership database with one problem planted per broken record.
[`examples/README.md`](examples/README.md) lists them, so you can check the tool finds each
one and nothing else.

## On your own migration

**1. Write a mapping.** One entry per target object: the source CSV, the key that links a
source row to its Salesforce record, and where each field comes from.

```json
{
  "describe_dir": "describe",
  "objects": {
    "Account": {
      "source": "legacy/organizations.csv",
      "key": {"source": "org_id", "target": "Legacy_Id__c"},
      "fields": {
        "Name": "org_name",
        "Type": {"column": "kind", "translate": {"C": "Community group", "S": "School"}},
        "AnnualRevenue": "annual_budget"
      }
    },
    "Contact": {
      "source": "legacy/people.csv",
      "key": {"source": "person_id", "target": "Legacy_Id__c"},
      "fields": {
        "LastName": "last_name",
        "Birthdate": {"column": "dob", "date_format": "%d/%m/%Y"},
        "AccountId": {"lookup": "Account", "column": "org_id"},
        "Description": {"const": "Migrated from the legacy system"}
      }
    }
  }
}
```

A field is a source column, or an object with one of `column` or `const`, plus any of:

| Option | Use |
| --- | --- |
| `translate` | Turn source codes into Salesforce values. A code with no entry is reported, never passed through quietly. |
| `date_format` | How the source writes dates, if not ISO or US month-first (`%d/%m/%Y`, for example). |
| `lookup` | The parent object. `column` then holds the parent's *source key*, and the tool works out the rest. |

The target key must be an external ID field. Parents are checked before children, whatever
order the mapping lists them in.

**2. Save the describes** of the target objects (read-only):

```
sfmc describe -m mapping.json --org my-sandbox
```

A describe shows what the user running it can see. If they don't have read access to a
field, the field is just not there: no error. `sfmc describe` warns when a mapped field is
missing, because a missing field usually means a permissions problem, not a field that
doesn't exist. I once spent a month treating an object as empty because of this.

**3. Simulate the load** and fix what it finds, in the source or the mapping:

```
sfmc simulate -m mapping.json
```

| Problem | Meaning |
| --- | --- |
| `NO_SOURCE` | Required in Salesforce, and nothing in the mapping feeds it |
| `EMPTY` | Required in Salesforce, and blank in this record |
| `TOO_LONG` | Longer than the field allows, or too many digits |
| `BAD_VALUE` | Not valid for the field's type: an email, date, number or checkbox that won't parse |
| `BAD_PICKLIST` | Not allowed by a restricted picklist |
| `UNMAPPED_CODE` | A source code with no entry in `translate` |
| `MISSING_KEY` / `DUPLICATE_KEY` | No migration key, or one shared by several source records |
| `ORPHAN` | Points at a parent that isn't in the parent's source |
| `PARENT_FAILS` | Points at a parent that will itself fail |

**4. After the load, export and reconcile** (the export is read-only):

```
sfmc export    -m mapping.json --org my-sandbox --out target
sfmc reconcile -m mapping.json -t target
```

Reconciliation runs four checks:

- **Counts.** Every source record is in Salesforce exactly once, and nothing else is.
  Missing records are split into those the simulation predicted would fail and those it
  didn't. Only the second group needs someone to look into it.
- **Relationships.** Each lookup is followed to its parent, and the parent's key is compared
  with the one in the source. A lookup to a record outside the migration is reported
  separately from one to the wrong record.
- **Fill counts and sums.** For each field, how many records have a value, and the total of
  every number field. These run on every matched record even when you sample, so a dropped
  column or a rounding problem can't slip through a sample.
- **Field values.** Each value compared, on every record or on `--sample N`. Truncated text
  is reported as `TRUNCATED`, not just `DIFFERENT`.

Use `--allow-extra` when the org already has records the migration didn't create.

## How values are compared

The same rules apply to both sides, so formatting differences don't count as differences:
`$1,250.50` equals `1250.5`, `Y` equals `true`, `3/4/2025` equals `2025-03-04`,
`Ann@Example.org` equals `ann@example.org`, and datetimes compare in UTC. Numbers are rounded
to the field's scale, half up, as Salesforce stores them. Dates without a `date_format` are
read month-first. Datetimes with no time zone are read as UTC.

## Reports

Each command writes a Markdown summary and a CSV with one row per problem to `sfmc-report/`
(change it with `--out`). The exit code is 0 when everything passes, 1 when there are
problems, and 2 when the inputs don't fit together. That makes it usable as a gate in a
pipeline.

**Reports contain keys, field names and problem codes, never data values.** Migration
sources are usually full of personal data, and reports get emailed around. Add
`--show-values` for a working copy that includes the values. Don't send that one around.

## Tests

```
python -m unittest discover -s tests -t .
```

## License

MIT
