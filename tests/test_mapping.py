import unittest

from sfmc.describe import ConfigError
from sfmc.mapping import load_project, read_sources

from .helpers import ACCOUNT_MAPPING, CONTACT_MAPPING, EXAMPLES, mini_project, write_csv


class MappingTest(unittest.TestCase):
    def test_example_loads_parents_first(self):
        p = load_project(EXAMPLES / "mapping.json")
        self.assertEqual(list(p.objects), ["Account", "Contact"])

    def test_children_listed_first_still_load_after_parents(self):
        p = load_project(mini_project({"Contact": CONTACT_MAPPING, "Account": ACCOUNT_MAPPING}))
        self.assertEqual(list(p.objects), ["Account", "Contact"])

    def test_key_is_added_to_fields(self):
        p = load_project(mini_project({"Account": ACCOUNT_MAPPING}))
        targets = [f.target for f in p.objects["Account"].fields]
        self.assertIn("Legacy_Id__c", targets)

    def assertConfigError(self, objects, fragment):
        with self.assertRaises(ConfigError) as cm:
            load_project(mini_project(objects))
        self.assertIn(fragment, str(cm.exception))

    def test_rejects_unknown_field(self):
        bad = {**ACCOUNT_MAPPING, "fields": {"Nmae": "name"}}
        self.assertConfigError({"Account": bad}, "'Nmae'")

    def test_rejects_key_that_is_not_an_external_id(self):
        bad = {**ACCOUNT_MAPPING, "key": {"source": "id", "target": "Name"}}
        self.assertConfigError({"Account": bad}, "external ID")

    def test_rejects_field_that_cannot_be_inserted(self):
        bad = {**ACCOUNT_MAPPING, "fields": {"Name": "name", "CreatedDate": "made"}}
        self.assertConfigError({"Account": bad}, "createable")

    def test_rejects_lookup_to_unmapped_object(self):
        self.assertConfigError({"Contact": CONTACT_MAPPING}, "isn't mapped")

    def test_rejects_lookup_on_a_non_lookup_field(self):
        bad = {**CONTACT_MAPPING, "fields": {"LastName": "last", "Title": {"lookup": "Account", "column": "org"}}}
        self.assertConfigError({"Account": ACCOUNT_MAPPING, "Contact": bad}, "not a lookup")

    def test_rejects_source_missing_a_column(self):
        path = mini_project({"Account": ACCOUNT_MAPPING})
        write_csv(path.parent / "src/orgs.csv", ["id", "name"], [["A1", "One"]])
        with self.assertRaises(ConfigError) as cm:
            read_sources(load_project(path))
        self.assertIn("revenue", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
