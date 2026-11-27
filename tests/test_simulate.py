import unittest

from sfmc.mapping import load_project, read_sources
from sfmc.simulate import simulate

from .helpers import ACCOUNT_MAPPING, CONTACT_MAPPING, EXAMPLES, mini_project, write_csv


class ExampleTest(unittest.TestCase):
    """The example data has one planted problem per record; each must be found, and only those."""

    @classmethod
    def setUpClass(cls):
        p = load_project(EXAMPLES / "mapping.json")
        cls.r = simulate(p, read_sources(p))

    def codes(self, obj):
        return {(i.key, i.field, i.code) for i in self.r[obj].issues}

    def test_counts(self):
        self.assertEqual((self.r["Account"].total, self.r["Account"].clean), (10, 8))
        self.assertEqual((self.r["Contact"].total, self.r["Contact"].clean), (28, 19))

    def test_account_problems(self):
        self.assertEqual(self.codes("Account"), {
            ("A-1009", "Name", "EMPTY"),
            ("A-1010", "Type", "UNMAPPED_CODE"),
        })

    def test_contact_problems(self):
        self.assertEqual(self.codes("Contact"), {
            ("P-2003", "LastName", "EMPTY"),
            ("P-2007", "Email", "BAD_VALUE"),
            ("P-2011", "Title", "TOO_LONG"),
            ("P-2014", "Membership_Status__c", "UNMAPPED_CODE"),
            ("P-2017", "AccountId", "ORPHAN"),
            ("P-2019", "AccountId", "PARENT_FAILS"),
            ("P-2022", "Legacy_Id__c", "DUPLICATE_KEY"),
            ("P-2025", "Birthdate", "BAD_VALUE"),
        })


class RuleTest(unittest.TestCase):
    def run_sim(self, orgs, people=None, contact_mapping=CONTACT_MAPPING):
        objects = {"Account": ACCOUNT_MAPPING}
        if people is not None:
            objects["Contact"] = contact_mapping
        path = mini_project(objects)
        write_csv(path.parent / "src/orgs.csv", ["id", "name", "revenue"], orgs)
        if people is not None:
            write_csv(path.parent / "src/people.csv",
                      ["id", "last", "email", "dob", "dues", "optout", "org"], people)
        p = load_project(path)
        return simulate(p, read_sources(p))

    def test_required_field_with_no_mapping_fails_every_record(self):
        mapping = {**CONTACT_MAPPING, "fields": {"Email": "email"}}
        r = self.run_sim([["A1", "One", "5"]], [["P1", "X", "a@b.co", "", "", "", ""]], mapping)
        self.assertEqual(r["Contact"].clean, 0)
        self.assertIn(("LastName", "NO_SOURCE"), r["Contact"].counts)

    def test_missing_key(self):
        r = self.run_sim([["", "One", "5"], ["A2", "Two", "6"]])
        self.assertEqual(r["Account"].clean, 1)
        self.assertIn(("Legacy_Id__c", "MISSING_KEY"), r["Account"].counts)

    def test_blank_lookup_is_fine_when_not_required(self):
        r = self.run_sim([["A1", "One", "5"]], [["P1", "Smith", "", "", "", "", ""]])
        self.assertTrue(r["Contact"].ok)


if __name__ == "__main__":
    unittest.main()
