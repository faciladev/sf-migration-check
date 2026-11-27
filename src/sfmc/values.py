"""Turn a raw value into the form Salesforce will store, or say why it can't be stored.

The same function is used on both sides of a comparison: on source values (what we expect
Salesforce to hold) and on exported target values (what it actually holds). So "1.50" and
"1.5", "Y" and "true", "3/4/2025" and "2025-03-04" compare equal, and real differences
don't hide behind formatting.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .describe import Field

TEXT_TYPES = {"string", "textarea", "phone", "url", "email", "combobox", "encryptedstring"}
DECIMAL_TYPES = {"double", "currency", "percent"}
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y", "%b %d, %Y")
DATETIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M")
TRUE = {"true", "t", "1", "yes", "y"}
FALSE = {"false", "f", "0", "no", "n"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ID_RE = re.compile(r"^[a-zA-Z0-9]{15}([a-zA-Z0-9]{3})?$")
MIN_DATE, MAX_DATE = date(1700, 1, 1), date(4000, 12, 31)


class ValueIssue(Exception):
    """A value Salesforce would refuse. `detail` never contains the value itself."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def is_blank(value) -> bool:
    return value is None or str(value).strip() == ""


def normalize(raw, field: Field, *, date_format: str | None = None) -> str | None:
    """Canonical string for `raw` as stored in `field`, or None when blank.

    Raises ValueIssue for a value the insert would reject.
    """
    t = field.type
    if is_blank(raw):
        return "false" if t == "boolean" else None
    s = str(raw).replace("\r\n", "\n").strip()

    if t in TEXT_TYPES or t == "picklist":
        if t == "email":
            s = s.lower()
            if not EMAIL_RE.match(s):
                raise ValueIssue("BAD_VALUE", "not a valid email address")
        if field.length and len(s) > field.length:
            raise ValueIssue("TOO_LONG", f"{len(s)} characters, limit {field.length}")
        if t == "picklist" and field.restricted_picklist and s not in field.picklist_values:
            raise ValueIssue("BAD_PICKLIST", "not an active value of a restricted picklist")
        return s

    if t == "multipicklist":
        parts = sorted({p.strip() for p in s.split(";") if p.strip()})
        if field.restricted_picklist:
            bad = [p for p in parts if p not in field.picklist_values]
            if bad:
                raise ValueIssue("BAD_PICKLIST", f"{len(bad)} value(s) not in a restricted picklist")
        return ";".join(parts)

    if t == "boolean":
        low = s.lower()
        if low in TRUE:
            return "true"
        if low in FALSE:
            return "false"
        raise ValueIssue("BAD_VALUE", "not a recognizable true/false value")

    if t == "int":
        d = _decimal(s)
        if d != d.to_integral_value():
            raise ValueIssue("BAD_VALUE", "has a fractional part, field holds whole numbers")
        if field.digits and abs(d) >= Decimal(10) ** field.digits:
            raise ValueIssue("TOO_LONG", f"more than {field.digits} digits")
        return str(int(d))

    if t in DECIMAL_TYPES:
        d = _decimal(s)
        q = d.quantize(Decimal(1).scaleb(-field.scale), rounding=ROUND_HALF_UP)
        if field.precision and abs(q) >= Decimal(10) ** (field.precision - field.scale):
            raise ValueIssue(
                "TOO_LONG", f"more than {field.precision - field.scale} digits before the point"
            )
        out = format(q.normalize(), "f")
        return "0" if out in ("-0", "0") else out

    if t == "date":
        d = _parse_date(s, date_format)
        if not MIN_DATE <= d <= MAX_DATE:
            raise ValueIssue("BAD_VALUE", "outside the dates Salesforce accepts (1700-4000)")
        return d.isoformat()

    if t == "datetime":
        return _parse_datetime(s, date_format)

    if t in ("id", "reference"):
        if not ID_RE.match(s):
            raise ValueIssue("BAD_VALUE", "not a 15- or 18-character Salesforce id")
        return s[:15]

    return s


def _decimal(s: str) -> Decimal:
    cleaned = s.replace(",", "").replace("$", "").replace("%", "").strip()
    try:
        d = Decimal(cleaned)
    except InvalidOperation:
        raise ValueIssue("BAD_VALUE", "not a number") from None
    if not d.is_finite():
        raise ValueIssue("BAD_VALUE", "not a finite number")
    return d


def _parse_date(s: str, fmt: str | None) -> date:
    if fmt:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            raise ValueIssue("BAD_VALUE", f"does not match date format {fmt}") from None
    # An exported date, or a datetime whose date part is what's wanted.
    if re.match(r"^\d{4}-\d{2}-\d{2}([T ]|$)", s):
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            raise ValueIssue("BAD_VALUE", "not a real calendar date") from None
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    raise ValueIssue("BAD_VALUE", "not a date in a recognized format")


def _parse_datetime(s: str, fmt: str | None) -> str:
    dt = None
    if fmt:
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            raise ValueIssue("BAD_VALUE", f"does not match datetime format {fmt}") from None
    else:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        # Python 3.10's fromisoformat wants "+0000" written as "+00:00".
        iso = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", iso)
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            for f in DATETIME_FORMATS + DATE_FORMATS:
                try:
                    dt = datetime.strptime(s, f)
                    break
                except ValueError:
                    continue
    if dt is None:
        raise ValueIssue("BAD_VALUE", "not a date and time in a recognized format")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)  # documented: naive source times are read as UTC
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
