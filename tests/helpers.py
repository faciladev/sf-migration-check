import csv
import json
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def mini_project(mapping_objects: dict) -> Path:
    """A temp folder with the example describe files and the given mapping. Returns mapping path."""
    tmp = Path(tempfile.mkdtemp(prefix="sfmc-test-"))
    shutil.copytree(EXAMPLES / "describe", tmp / "describe")
    path = tmp / "mapping.json"
    path.write_text(json.dumps({"describe_dir": "describe", "objects": mapping_objects}))
    return path


ACCOUNT_MAPPING = {
    "source": "src/orgs.csv",
    "key": {"source": "id", "target": "Legacy_Id__c"},
    "fields": {"Name": "name", "AnnualRevenue": "revenue"},
}
CONTACT_MAPPING = {
    "source": "src/people.csv",
    "key": {"source": "id", "target": "Legacy_Id__c"},
    "fields": {
        "LastName": "last",
        "Email": "email",
        "Birthdate": "dob",
        "Dues_Paid__c": "dues",
        "HasOptedOutOfEmail": "optout",
        "AccountId": {"lookup": "Account", "column": "org"},
    },
}
