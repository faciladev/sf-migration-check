import unittest

from sfmc.describe import Field
from sfmc.values import ValueIssue, normalize


def f(type_, **kw):
    return Field(name="X", type=type_, **kw)


class NormalizeTest(unittest.TestCase):
    def issue(self, raw, field, **kw):
        with self.assertRaises(ValueIssue) as cm:
            normalize(raw, field, **kw)
        return cm.exception.code

    def test_blank_is_none_except_checkbox(self):
        self.assertIsNone(normalize("  ", f("string", length=10)))
        self.assertIsNone(normalize(None, f("date")))
        self.assertEqual(normalize("", f("boolean")), "false")

    def test_text_length_and_whitespace(self):
        self.assertEqual(normalize("  hi \r\nthere ", f("textarea", length=20)), "hi \nthere")
        self.assertEqual(self.issue("x" * 11, f("string", length=10)), "TOO_LONG")

    def test_email(self):
        self.assertEqual(normalize("Ruth.Alemu@Example.org", f("email", length=80)), "ruth.alemu@example.org")
        self.assertEqual(self.issue("jo.mensah@", f("email", length=80)), "BAD_VALUE")

    def test_issue_detail_never_contains_the_value(self):
        with self.assertRaises(ValueIssue) as cm:
            normalize("secret@", f("email", length=80))
        self.assertNotIn("secret", cm.exception.detail)

    def test_picklists(self):
        restricted = f("picklist", length=255, restricted_picklist=True, picklist_values=["Active"])
        self.assertEqual(normalize("Active", restricted), "Active")
        self.assertEqual(self.issue("active", restricted), "BAD_PICKLIST")
        open_ = f("picklist", length=255, picklist_values=["Active"])
        self.assertEqual(normalize("Anything", open_), "Anything")
        multi = f("multipicklist", picklist_values=["A", "B"], restricted_picklist=True)
        self.assertEqual(normalize("B; A;A", multi), "A;B")
        self.assertEqual(self.issue("A;C", multi), "BAD_PICKLIST")

    def test_boolean(self):
        for raw in ("Y", "true", "1", "YES"):
            self.assertEqual(normalize(raw, f("boolean")), "true")
        self.assertEqual(normalize("N", f("boolean")), "false")
        self.assertEqual(self.issue("maybe", f("boolean")), "BAD_VALUE")

    def test_numbers_compare_equal_across_formats(self):
        cur = f("currency", precision=16, scale=2)
        self.assertEqual(normalize("$1,250.50", cur), normalize("1250.5", cur))
        self.assertEqual(normalize("45.0", cur), "45")
        self.assertEqual(normalize("0.005", cur), "0.01")  # rounds half up, as Salesforce does
        self.assertEqual(self.issue("1e20", cur), "TOO_LONG")
        self.assertEqual(self.issue("abc", cur), "BAD_VALUE")
        i = f("int", digits=3)
        self.assertEqual(normalize("12.0", i), "12")
        self.assertEqual(self.issue("1.5", i), "BAD_VALUE")
        self.assertEqual(self.issue("1000", i), "TOO_LONG")

    def test_dates(self):
        d = f("date")
        self.assertEqual(normalize("2025-03-04", d), "2025-03-04")
        self.assertEqual(normalize("3/4/2025", d), "2025-03-04")  # US order by default
        self.assertEqual(normalize("04/03/2025", d, date_format="%d/%m/%Y"), "2025-03-04")
        self.assertEqual(normalize("2025-03-04T00:00:00.000Z", d), "2025-03-04")
        self.assertEqual(self.issue("31/02/1980", d), "BAD_VALUE")
        self.assertEqual(self.issue("2025-02-30", d), "BAD_VALUE")
        self.assertEqual(self.issue("1650-01-01", d), "BAD_VALUE")

    def test_datetimes_compare_in_utc(self):
        dt = f("datetime")
        self.assertEqual(normalize("2026-11-26T10:37:45.000Z", dt), "2026-11-26T10:37:45Z")
        self.assertEqual(normalize("2026-11-26T13:37:45+0300", dt), "2026-11-26T10:37:45Z")
        self.assertEqual(normalize("2026-11-26 10:37:45", dt), "2026-11-26T10:37:45Z")

    def test_ids_compare_on_first_15_characters(self):
        ref = f("reference")
        self.assertEqual(normalize("0015g00000001AAAAAA"[:18], ref), "0015g00000001AA")
        self.assertEqual(self.issue("not-an-id", ref), "BAD_VALUE")


if __name__ == "__main__":
    unittest.main()
