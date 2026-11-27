import unittest

from sfmc.mapping import load_project, read_csv, read_sources
from sfmc.reconcile import reconcile

from .helpers import ACCOUNT_MAPPING, CONTACT_MAPPING, EXAMPLES, mini_project, write_csv

A1, A2 = "001000000000001AAA", "001000000000002AAA"
SRC_ORGS = [["A1", "One", "1,000"], ["A2", "Two", "2500.00"]]
SRC_PEOPLE = [
    ["P1", "Smith", "Ann@Example.org", "03/04/1990", "$45", "Y", "A1"],
    ["P2", "Jones", "", "", "", "", "A2"],
]
TGT_ACC_HEADER = ["Id", "Legacy_Id__c", "Name", "AnnualRevenue"]
TGT_CON_HEADER = ["Id", "Legacy_Id__c", "LastName", "Email", "Birthdate", "Dues_Paid__c",
                  "HasOptedOutOfEmail", "AccountId"]


def tgt_people(**changes):
    rows = {
        "P1": ["003000000000001AAA", "P1", "Smith", "ann@example.org", "1990-03-04", "45.0", "true", A1],
        "P2": ["003000000000002AAA", "P2", "Jones", "", "", "", "false", A2],
    }
    for key, (col, value) in changes.items():
        rows[key][TGT_CON_HEADER.index(col)] = value
    return list(rows.values())


def run(tgt_people_rows, tgt_orgs=None, **kw):
    path = mini_project({"Account": ACCOUNT_MAPPING, "Contact": CONTACT_MAPPING})
    base = path.parent
    write_csv(base / "src/orgs.csv", ["id", "name", "revenue"], SRC_ORGS)
    write_csv(base / "src/people.csv", ["id", "last", "email", "dob", "dues", "optout", "org"], SRC_PEOPLE)
    write_csv(base / "tgt/Account.csv", TGT_ACC_HEADER,
              tgt_orgs or [[A1, "A1", "One", "1000.0"], [A2, "A2", "Two", "2500"]])
    write_csv(base / "tgt/Contact.csv", TGT_CON_HEADER, tgt_people_rows)
    p = load_project(path)
    targets = {n: read_csv(base / f"tgt/{n}.csv") for n in p.objects}
    return reconcile(p, read_sources(p), targets, **kw)


class ReconcileTest(unittest.TestCase):
    def test_same_data_in_salesforce_formats_passes(self):
        r = run(tgt_people())
        self.assertTrue(all(o.ok() for o in r.values()), [o.diffs for o in r.values()])
        self.assertEqual(r["Contact"].relationships["AccountId"]["ok"], 2)

    def test_lookup_to_the_wrong_parent(self):
        r = run(tgt_people(P1=("AccountId", A2)))
        self.assertEqual([(d.key, d.kind) for d in r["Contact"].diffs], [("P1", "WRONG_PARENT")])
        self.assertEqual(r["Contact"].relationships["AccountId"]["wrong"], 1)

    def test_lookup_to_a_record_outside_the_migration(self):
        r = run(tgt_people(P1=("AccountId", "001000000000099AAA")))
        self.assertEqual(r["Contact"].diffs[0].kind, "OUTSIDE_PARENT")
        self.assertEqual(r["Contact"].relationships["AccountId"]["outside"], 1)

    def test_truncated_and_missing_values(self):
        r = run(tgt_people(P1=("LastName", "Smi"), P2=("LastName", "")))
        kinds = {(d.key, d.kind) for d in r["Contact"].diffs}
        self.assertEqual(kinds, {("P1", "TRUNCATED"), ("P2", "MISSING_VALUE")})

    def test_sums_catch_a_change_even_when_sampling_skips_it(self):
        orgs = [[A1, "A1", "One", "1000"], [A2, "A2", "Two", "2400"]]
        r = run(tgt_people(), orgs, sample=1, seed=3)
        acc = r["Account"]
        self.assertEqual(acc.compared_records, 1)
        revenue = next(t for t in acc.totals if t.field == "AnnualRevenue")
        self.assertFalse(revenue.ok)
        self.assertFalse(acc.ok())

    def test_sampling_is_repeatable(self):
        a = run(tgt_people(), sample=1, seed=7)
        b = run(tgt_people(), sample=1, seed=7)
        self.assertEqual(a["Contact"].compared_values, b["Contact"].compared_values)

    def test_missing_extra_and_loaded_twice(self):
        rows = tgt_people()
        rows = [rows[0], rows[0][:], ["003000000000009AAA", "P9", "Hand", "", "", "", "false", ""]]
        r = run(rows)["Contact"]
        self.assertEqual(r.missing, ["P2"])
        self.assertEqual(r.extra, ["P9"])
        self.assertEqual(r.duplicate_target_keys, ["P1"])
        self.assertTrue(not r.ok(allow_extra=True))

    def test_extra_records_can_be_allowed(self):
        rows = tgt_people() + [["003000000000009AAA", "P9", "Hand", "", "", "", "false", ""]]
        r = run(rows)["Contact"]
        self.assertFalse(r.ok())
        self.assertTrue(r.ok(allow_extra=True))


class ExampleTest(unittest.TestCase):
    def test_finds_exactly_the_planted_differences(self):
        p = load_project(EXAMPLES / "mapping.json")
        targets = {n: read_csv(EXAMPLES / "target" / f"{n}.csv") for n in p.objects}
        r = reconcile(p, read_sources(p), targets)
        found = {(o, d.key, d.field, d.kind) for o, res in r.items() for d in res.diffs}
        self.assertEqual(found, {
            ("Account", "A-1004", "AnnualRevenue", "DIFFERENT"),
            ("Contact", "P-2008", "Phone", "DIFFERENT"),
            ("Contact", "P-2012", "Title", "TRUNCATED"),
            ("Contact", "P-2015", "AccountId", "WRONG_PARENT"),
            ("Contact", "P-2020", "Dues_Paid__c", "MISSING_VALUE"),
        })
        self.assertEqual(r["Contact"].extra, ["P-9001"])
        self.assertIn("P-2005", r["Contact"].missing)


if __name__ == "__main__":
    unittest.main()
