"""A-478 admission check. The label document and the scan text stay in the Gym."""

import base64
import binascii
import re
import tempfile

from anvil.rlgym.catalog import bank_snapshot
from anvil.rlgym.common import require

_RECIPE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SINGLE_WORD = re.compile(r"\w+")
_LABEL_SCHEMA = "adi.bank-dataset.labels.v1"


def _label_pattern(labels, fact_map):
    markers = {_LABEL_SCHEMA, labels.get("schema_version"), labels.get("about")}
    identifiers = set()
    for case in labels["cases"].values():
        for fact, label in case["labels"].items():
            markers.update((fact, label.get("planted_by")))
            recipe = label.get("recipe")
            if recipe:
                if not _SINGLE_WORD.fullmatch(recipe.strip()):
                    markers.add(recipe)
                identifiers.update(t for t in _RECIPE_IDENTIFIER.findall(recipe) if "_" in t)
    for fact in fact_map.get("facts", {}).values():
        for mapping in (fact, *fact.get("maps", ())):
            if mapping.get("status") == "dataset_label" or mapping.get("from") == "dataset_label":
                markers.add(mapping.get("compute", {}).get("key"))
    rules = [re.escape(marker) for marker in sorted(markers - {None, ""})]
    rules.extend(r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])" for token in sorted(identifiers))
    return re.compile("|".join(rules), re.IGNORECASE | re.ASCII)


class LabelGuard:
    """Keep scan markers private and check decoded response keys and text."""

    def __init__(self, bank, fact_map):
        labels = bank_snapshot.verify(bank, grading=True)
        require(labels is not None, "CONTENT_BLOCKED", "The run tenant has no verified snapshot")
        self.pattern = _label_pattern(labels, fact_map)

    def matches(self, value):
        if isinstance(value, str):
            return self.pattern.search(value) is not None
        if isinstance(value, dict):
            if value.get("encoding") == "base64" and isinstance(value.get("data"), str):
                try:
                    decoded = base64.b64decode(value["data"], validate=True)
                except binascii.Error:
                    return True
                if self.matches(decoded.decode("utf-8", errors="replace")):
                    return True
            return any(self.matches(key) or self.matches(item) for key, item in value.items())
        if isinstance(value, (list, tuple)):
            return any(self.matches(item) for item in value)
        return False

    def require_response(self, value):
        require(not self.matches(value), "CONTENT_BLOCKED", "The environment failed the private truth-label scan")

    def require_tenant(self, dump_restored):
        """Scan pg_dump stdout from the database restored for this run."""
        with tempfile.TemporaryFile() as dump:
            dump_restored(dump)
            require(dump.tell() > 0, "CONTENT_BLOCKED", "The restored tenant scan returned no data")
            dump.seek(0)
            require(
                not any(self.matches(line.decode("utf-8")) for line in dump),
                "CONTENT_BLOCKED",
                "The restored tenant failed the private truth-label scan",
            )


def require_clean(bank, fact_map, dump_restored):
    """Scan a plain SQL dump from the restored database before enabling any tool.

    The provisioning caller writes pg_dump stdout directly to the private file.
    A hit is reported without its marker, case ID or SQL text.
    """
    LabelGuard(bank, fact_map).require_tenant(dump_restored)


def suite_fact_map(c, workspace, suite_version_id):
    from anvil.rlgym.zen_grading import service

    pin = service.library_pin(c, workspace, suite_version_id)
    if not pin:
        return {}
    row = service._by_id(c, workspace, "zen_fact_maps", pin["fact_map_id"])
    require(row and isinstance(row.get("fact_map"), dict), "CONTENT_BLOCKED",
            "The suite's private fact map is unavailable")
    return row["fact_map"]
