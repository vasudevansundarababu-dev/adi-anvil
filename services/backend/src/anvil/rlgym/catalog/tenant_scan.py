"""A-478 admission check. The label document and the scan text stay in the Gym."""

import re
import tempfile

from anvil.rlgym.catalog import bank_snapshot
from anvil.rlgym.common import require

_RECIPE_IDENTIFIER = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_DICTIONARY_WORD = re.compile(r"[A-Za-z]+")


def _label_pattern(labels, fact_map):
    markers = {labels.get("schema_version"), labels.get("about")}
    for case in labels["cases"].values():
        for fact, label in case["labels"].items():
            markers.update((fact, label.get("planted_by")))
            recipe = label.get("recipe")
            if recipe and not _DICTIONARY_WORD.fullmatch(recipe.strip()):
                markers.add(recipe)
                markers.update(_RECIPE_IDENTIFIER.findall(recipe))
    for fact in fact_map.get("facts", {}).values():
        for mapping in fact.get("maps", ()):
            if mapping.get("status") == "dataset_label":
                markers.add(mapping.get("compute", {}).get("key"))
    text = markers - {None, ""}
    if not text:
        return None
    return re.compile("|".join(re.escape(marker) for marker in sorted(text)), re.IGNORECASE)


class LabelGuard:
    """Keep scan markers private and check decoded response keys and text."""

    def __init__(self, bank, fact_map):
        labels = bank_snapshot.verify(bank, grading=True)
        require(labels is not None, "CONTENT_BLOCKED", "The run tenant has no verified snapshot")
        self.pattern = _label_pattern(labels, fact_map)

    def matches(self, value):
        if isinstance(value, str):
            return self.pattern is not None and self.pattern.search(value) is not None
        if isinstance(value, dict):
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
