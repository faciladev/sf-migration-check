"""Exclusions, the count chain and the hand-check sheet."""
import unittest

from sfmc.chain import build_chains, load_counts
from sfmc.describe import ConfigError
from sfmc.exclusions import load_exclusions
from sfmc.handcheck import hand_check
from sfmc.mapping import load_project, read_csv, read_sources
from sfmc.reconcile import reconcile
from sfmc.simulate import simulate

from .helpers import ACCOUNT_MAPPING, CONTACT_MAPPING, mini_project, write_csv

A1, A2, A3 = "001000000000001AAA", "001000000000002AAA", "001000000000003AAA"
PEOPLE_HEADER = ["id", "last", "email", "dob", "dues", "optout", "org"]
TGT_CON_HEADER = ["Id", "Legacy_Id__c", "LastName", "Email", "Birthdate", "Dues_Paid__c",
                  "HasOptedOutOfEmail", "AccountId"]


def setup(orgs, people, tgt_orgs, tgt_people, exclusions=None, counts=None):
    path = mini_project({"Account": ACCOUNT_MAPPING, "Contact": CONTACT_MAPPING})
    base = path.parent
    write_csv(base / "src/orgs.csv", ["id", "name", "revenue"], orgs)
    write_csv(base / "src/people.csv", PEOPLE_HEADER, people)
    write_csv(base / "tgt/Account.csv", ["Id", "Legacy_Id__c", "Name", "AnnualRevenue"], tgt_orgs)
    write_csv(base / "tgt/Contact.csv", TGT_CON_HEADER, tgt_people)
    if exclusions is not None:
        write_csv(base / "exclusions.csv", ["object", "key", "reason"], exclusions)
    if counts is not None:
        write_csv(base / "counts.csv", ["stage", "object", "count"], counts)
    p = load_project(path)
    targets = {n: read_csv(base / f"tgt/{n}.csv") for n in p.objects}
    return p, base, read_sources(p), targets


ORGS = [["A1", "One", "1"], ["A2", "Two", "2"], ["A3", "Three", "3"]]
PEOPLE = [
    ["P1", "Smith", "", "", "", "", "A1"],
    ["P2", "Jones", "", "", "", "", "A2"],
    ["P3", "Brown", "", "", "", "", "A3"],
]
TGT_ORGS = [[A1, "A1", "One", "1"], [A2, "A2", "Two", "2"]]  # A3 left out
TGT_PEOPLE = [
    ["003000000000001AAA", "P1", "Smith", "", "", "", "false", A1],
    ["003000000000002AAA", "P2", "Jones", "", "", "", "false", A2],
]  # P3 left out with its organization


class ExclusionsTest(unittest.TestCase):
    def test_excluded_records_are_accounted_for(self):
        p, base, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE, exclusions=[
            ["Account", "A3", "Closed"], ["Contact", "P3", "Member of a closed organization"],
        ])
        ex = load_exclusions(base / "exclusions.csv", p)
        r = reconcile(p, src, tgt, exclusions=ex)
        self.assertEqual(r["Account"].excluded, {"A3": "Closed"})
        self.assertEqual(r["Account"].missing, [])
        self.assertTrue(r["Account"].ok() and r["Contact"].ok())
        s = simulate(p, src, ex)
        self.assertEqual((s["Account"].excluded, s["Account"].clean), (1, 2))
        self.assertTrue(s["Contact"].ok)

    def test_child_of_an_excluded_parent_is_flagged(self):
        p, base, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE,
                                  exclusions=[["Account", "A3", "Closed"]])
        s = simulate(p, src, load_exclusions(base / "exclusions.csv", p))
        self.assertIn(("AccountId", "PARENT_EXCLUDED"), s["Contact"].counts)

    def test_excluded_but_loaded_fails(self):
        p, base, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE,
                                  exclusions=[["Account", "A2", "Duplicate of A1"]])
        r = reconcile(p, src, tgt, exclusions=load_exclusions(base / "exclusions.csv", p))
        self.assertEqual(r["Account"].excluded_but_loaded, ["A2"])
        self.assertFalse(r["Account"].ok())

    def test_unknown_key_is_reported(self):
        p, base, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE,
                                  exclusions=[["Account", "A33", "Typo"]])
        r = reconcile(p, src, tgt, exclusions=load_exclusions(base / "exclusions.csv", p))
        self.assertEqual(r["Account"].unknown_exclusions, ["A33"])
        self.assertEqual(r["Account"].missing, ["A3"])

    def test_every_exclusion_needs_a_reason(self):
        p, base, *_ = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE, exclusions=[["Account", "A3", " "]])
        with self.assertRaises(ConfigError) as cm:
            load_exclusions(base / "exclusions.csv", p)
        self.assertIn("no reason", str(cm.exception))


class ChainTest(unittest.TestCase):
    def chains(self, counts, excluded=None, people=PEOPLE):
        p, base, src, tgt = setup(ORGS, people, TGT_ORGS, TGT_PEOPLE, counts=counts)
        return build_chains(p, load_counts(base / "counts.csv", p), src, tgt, excluded or {})

    def test_default_order_and_first_break(self):
        c = self.chains([["database", "Account", "4"]])["Account"]
        self.assertEqual([s.name for s in c.stages], ["database", "source CSV", "Salesforce"])
        self.assertEqual([s.count for s in c.stages], [4, 3, 2])
        self.assertEqual(c.first_break, 1)

    def test_markers_place_measured_steps(self):
        c = self.chains([
            ["database", "Account", "3"], ["@csv", "Account", ""],
            ["staging", "Account", "3"], ["@salesforce", "Account", ""],
        ])["Account"]
        self.assertEqual([s.name for s in c.stages], ["database", "source CSV", "staging", "Salesforce"])
        self.assertEqual(c.stages[c.first_break].name, "Salesforce")

    def test_exclusions_are_added_back_at_salesforce(self):
        c = self.chains([["database", "Account", "3"]], excluded={"Account": 1})["Account"]
        self.assertTrue(c.ok)

    def test_counts_records_not_lines(self):
        people = [["P1", "Smith\nJr", "", "", "", "", "A1"], ["P2", "Jones", "", "", "", "", "A2"]]
        c = self.chains([["database", "Contact", "2"]], people=people)["Contact"]
        self.assertEqual(c.stages[1].count, 2)

    def test_bad_count(self):
        with self.assertRaises(ConfigError):
            self.chains([["database", "Account", "about 3"]])


class HandCheckTest(unittest.TestCase):
    def test_same_seed_same_records(self):
        p, _, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE)
        a = hand_check(p, src, tgt, size=1, seed=11)
        b = hand_check(p, src, tgt, size=1, seed=11)
        self.assertEqual(a.keys, b.keys)

    def test_children_are_listed_under_their_parent(self):
        p, _, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, TGT_PEOPLE)
        hc = hand_check(p, src, tgt, size=2, seed=0)
        child_rows = [r for r in hc.rows if r["object"] == "Contact"]
        self.assertTrue(child_rows)
        for r in child_rows:
            self.assertIn(f"under {('A1' if r['key'] == 'P1' else 'A2')}", r["relation"])

    def test_child_attached_to_the_wrong_parent_shows_on_both(self):
        wrong = [TGT_PEOPLE[0][:-1] + [A2], TGT_PEOPLE[1]]  # P1 linked to A2
        p, _, src, tgt = setup(ORGS, PEOPLE, TGT_ORGS, wrong)
        hc = hand_check(p, src, tgt, size=2, seed=0)
        p1 = {(r["relation"], r["extract_value"], r["salesforce_value"])
              for r in hc.rows if r["key"] == "P1" and r["field"] == "(record)"}
        self.assertEqual(p1, {
            ("Contact under A1 via AccountId", "linked here", "not linked here"),
            ("Contact under A2 via AccountId", "not linked here", "linked here"),
        })


if __name__ == "__main__":
    unittest.main()
