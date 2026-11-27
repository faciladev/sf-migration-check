# Example: a membership database moving into Salesforce

Made-up data: a small association's legacy database of member organizations and people,
mapped to Account and Contact. Every name, email and number is invented.

| File | What it is |
| --- | --- |
| `legacy/organizations.csv`, `legacy/people.csv` | The source export |
| `describe/Account.json`, `describe/Contact.json` | Trimmed describes of the target objects, in the shape `sf sobject describe --json` returns |
| `mapping.json` | Which column feeds which field |
| `target/Account.csv`, `target/Contact.csv` | What Salesforce holds after the load, as `sfmc export` would save it |
| `exclusions.csv` | One organization left out on purpose, with the reason |
| `counts.csv` | Counts the member database reported, for the count chain |

## Problems planted in the source (found by `simulate`)

| Record | Problem |
| --- | --- |
| A-1009 | Organization with no name (Name is required) |
| A-1010 | Organization type code `X`, which the mapping doesn't translate |
| P-2003 | No last name (LastName is required) |
| P-2007 | Email `jo.mensah@` |
| P-2011 | Job title of 141 characters; the field holds 128 |
| P-2014 | Membership status code `S`, which the mapping doesn't translate |
| P-2017 | Belongs to organization A-1099, which isn't in the source |
| P-2019 | Belongs to A-1009, which will itself fail |
| P-2022 | Two source rows share this key |
| P-2025 | Birth date `31/02/1980`: day-first, and February 31st anyway |

## Problems planted in the load (found by `reconcile`)

| Record | Problem |
| --- | --- |
| P-2005 | Never arrived, though nothing was wrong with it in the source |
| P-9001 | In Salesforce but not in the source: created by hand |
| A-1004 | Annual revenue 61,000 became 16,000 |
| P-2008 | Two digits of the phone number swapped |
| P-2012 | Title cut to 24 characters |
| P-2015 | Linked to the wrong organization |
| P-2020 | Dues paid lost |

Everything else in `target/` is the source in the formats Salesforce exports (lowercased
emails, ISO dates, `45.0` for `$45`, `true` for `Y`), and none of it shows up as a
difference.

## The count chain and exclusions

```
sfmc reconcile -m examples/mapping.json -t examples/target \
  --exclusions examples/exclusions.csv --counts examples/counts.csv
```

The member database reports 29 people, but `legacy/people.csv` holds 28: one record was lost
in the extract, and the chain breaks at the source CSV. A-1010 is on the exclusions list, so
it isn't counted as missing; A-1009 isn't, so it still is.

## Hand check

```
sfmc handcheck -m examples/mapping.json -t examples/target --size 3
```
