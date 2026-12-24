"""A-478 admission check. The label document and the scan text stay in the Gym."""

import re
import tempfile

from anvil.rlgym.catalog import bank_snapshot
from anvil.rlgym.common import require


def _label_pattern(labels, fact_map):
    markers = {labels.get("schema_version"), labels.get("about")}
    for case in labels["cases"].values():
        for fact, label in case["labels"].items():
            markers.update((fact, label.get("planted_by"), label.get("recipe")))
    for fact in fact_map.get("facts", {}).values():
        for mapping in fact.get("maps", ()):
            if mapping.get("status") == "dataset_label":
                markers.add(mapping.get("compute", {}).get("key"))
    text = markers - {None, ""}
    if not text:
        return None
    return re.compile("|".join(re.escape(marker) for marker in sorted(text)), re.IGNORECASE)


def require_clean(bank, fact_map, dump_restored):
    """Scan a plain SQL dump from the restored database before enabling any tool.

    The provisioning caller writes pg_dump stdout directly to the private file.
    A hit is reported without its marker, case ID or SQL text.
    """
    labels = bank_snapshot.verify(bank, grading=True)
    require(labels is not None, "CONTENT_BLOCKED", "The run tenant has no verified snapshot")
    pattern = _label_pattern(labels, fact_map)
    with tempfile.TemporaryFile() as dump:
        dump_restored(dump)
        require(dump.tell() > 0, "CONTENT_BLOCKED", "The restored tenant scan returned no data")
        dump.seek(0)
        require(
            not pattern or not any(pattern.search(line.decode("utf-8")) for line in dump),
            "CONTENT_BLOCKED",
            "The restored tenant failed the private truth-label scan",
        )
