"""A-478 admission check. The label document and the scan text stay in the Gym."""

import base64
import binascii
import hashlib
import io
import logging
import re
import struct
import tempfile
import zipfile
import zlib

from pypdf import PdfReader

from anvil.rlgym.catalog import bank_snapshot
from anvil.rlgym.common import require

_RECIPE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SINGLE_WORD = re.compile(r"\w+")
_LABEL_SCHEMA = "adi.bank-dataset.labels.v1"
_PDF_STREAM = re.compile(rb"(?:^|[\x00\t\n\f\r ()<>\[\]{}/%])stream(?=$|[\x00\t\n\f\r ()<>\[\]{}/%])")
_LOG = logging.getLogger(__name__)
_ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00",
                  b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _image_without_text(data: bytes) -> bool:
    """Accept non-interlaced PNGs with only image chunks and no trailing payload."""
    if not data.startswith(_PNG_SIGNATURE):
        return False
    offset = len(_PNG_SIGNATURE)
    row_bytes = height = 0
    compressed = bytearray()
    while offset + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + size
        if end > len(data) or kind not in {b"IHDR", b"IDAT", b"IEND"}:
            return False
        crc = struct.unpack_from(">I", data, end - 4)[0]
        if zlib.crc32(data[offset + 4:end - 4]) != crc:
            return False
        if offset == len(_PNG_SIGNATURE):
            if kind != b"IHDR" or size != 13:
                return False
            width, height, depth, color, compression, filtering, interlace = struct.unpack_from(
                ">IIBBBBB", data, offset + 8
            )
            channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color)
            if not width or not height or not channels or compression or filtering or interlace:
                return False
            if depth not in (8, 16) and not (color == 0 and depth in (1, 2, 4)):
                return False
            row_bytes = 1 + (width * depth * channels + 7) // 8
        elif kind == b"IHDR":
            return False
        if kind == b"IDAT":
            compressed.extend(data[offset + 8 : end - 4])
        if kind == b"IEND":
            pixels_size = height * row_bytes
            if size or end != len(data) or not compressed or pixels_size > 32 * 1024 * 1024:
                return False
            reader = zlib.decompressobj()
            try:
                pixels = reader.decompress(compressed, pixels_size + 1)
            except zlib.error:
                return False
            return (
                len(pixels) == pixels_size and reader.eof and not reader.unused_data
                and all(mode <= 4 for mode in pixels[::row_bytes])
            )
        offset = end
    return False


def _is_plain_text(data: bytes) -> bool:
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    return all(character.isprintable() or character in "\n\r\t\f" for character in decoded)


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
        self.document_names = {}

    def matches_document(self, name, data, malformed_pdfs):
        if self.pattern.search(name):
            return True
        require(
            not (data.startswith(_ARCHIVE_MAGIC) or zipfile.is_zipfile(io.BytesIO(data))),
            "CONTENT_BLOCKED", f"Cannot scan archive or compressed document {name!r}",
        )
        raw_hit = self.pattern.search(data.decode("utf-8", errors="replace")) is not None
        pdf_offset = data.find(b"%PDF-")
        if pdf_offset == -1:
            require(
                _is_plain_text(data) or _image_without_text(data),
                "CONTENT_BLOCKED", f"Cannot scan binary document {name!r}",
            )
            return raw_hit
        try:
            pages = [" ".join(page.extract_text().split()) for page in PdfReader(io.BytesIO(data[pdf_offset:])).pages]
        except Exception:
            require(
                not _PDF_STREAM.search(data), "CONTENT_BLOCKED",
                f"Cannot scan malformed PDF {name!r}: it contains a stream",
            )
            require(_is_plain_text(data), "CONTENT_BLOCKED", f"Cannot scan malformed binary PDF {name!r}")
            malformed_pdfs.append(name)
            _LOG.warning("PDF parse failed, scanned raw bytes: %r", name)
            return raw_hit
        return raw_hit or any(self.pattern.search(page) for page in pages)

    def matches(self, value, malformed_pdfs=None):
        if malformed_pdfs is None:
            malformed_pdfs = []
        if isinstance(value, str):
            return self.pattern.search(value) is not None
        if isinstance(value, dict):
            if value.get("encoding") == "base64" and isinstance(value.get("data"), str):
                try:
                    decoded = base64.b64decode(value["data"], validate=True)
                except binascii.Error:
                    return True
                name = next((value[key] for key in ("name", "filename", "path")
                             if isinstance(value.get(key), str) and value[key]), None)
                if name is None:
                    digest = hashlib.sha256(decoded).hexdigest()
                    name = self.document_names.get(digest, f"attachment sha256:{digest}")
                if self.matches_document(name, decoded, malformed_pdfs):
                    return True
            return any(self.matches(key, malformed_pdfs) or self.matches(item, malformed_pdfs)
                       for key, item in value.items())
        if isinstance(value, (list, tuple)):
            return any(self.matches(item, malformed_pdfs) for item in value)
        return False

    def require_response(self, value):
        malformed_pdfs = []
        require(
            not self.matches(value, malformed_pdfs), "CONTENT_BLOCKED",
            "The environment failed the private truth-label scan",
        )
        return malformed_pdfs

    def require_tenant(self, dump_restored, directory=None):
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
        malformed_pdfs = []
        if directory is not None:
            for folder in ("tenant/content", "case-files"):
                for path in sorted((directory / folder).rglob("*")):
                    name = path.relative_to(directory).as_posix()
                    require(
                        not path.is_symlink(), "CONTENT_BLOCKED", f"Document tree contains a symbolic link: {name!r}",
                    )
                    if path.is_file():
                        data = path.read_bytes()
                        require(
                            not self.matches_document(name, data, malformed_pdfs), "CONTENT_BLOCKED",
                            "The restored tenant failed the private truth-label scan",
                        )
                        self.document_names.setdefault(hashlib.sha256(data).hexdigest(), name)
        return malformed_pdfs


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
