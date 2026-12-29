"""Select owned rows, forward lookups, and their own details from graph bindings."""

from collections import defaultdict, deque
from enum import IntEnum

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading.case_links import (
    _columns,
    _graph_bindings,
    _key,
    _links,
    _lookup_detail,
)
from anvil.rlgym.zen_grading.run_facts import _table_aliases

OWNED = {"detail", "history"}


class Reach(IntEnum):
    LOOKUP_DETAIL = -1
    REFERENCE = 0
    FORWARD_DETAIL = 1
    OWNED = 2
    ANCHOR = 3
    PARTY = 4


class Membership:
    def __init__(self, model):
        self.entities = {f"{row['schema']}.{row['table']}": row for row in model["entities"]}
        self.bindings = _graph_bindings(model, self.entities)
        require(self.bindings, "CONTENT_BLOCKED", "The released grading model does not declare graph bindings")
        self.roles = {table: set().union(*roles.values()) for table, roles in self.bindings.items()}
        self.links = _links(self.entities, {})
        self.aliases = _table_aliases(self.entities)

    def anchors(self, case, case_records, read):
        """Resolve the staged case inventory's native IDs and external references."""
        seeds = defaultdict(list)
        for record in case_records:
            table = self.aliases.get(record["record_type"])
            if not self._is_primary(table):
                continue
            rows = self._resolve(table, record["record_ref"], read)
            require(len(rows) == 1, "CONTENT_BLOCKED", "A case record does not resolve to one native anchor")
            seeds[table].extend(rows)
        # The inventory carries the application and the subject's external IDs even
        # when it has no duplicate case-record row for them.
        subject_entities = set()
        for member in ("subject_party_id", "application_id"):
            ref = case.get(member)
            if not ref:
                continue
            table, row = self._external_anchor(ref, seeds, read)
            seeds[table].append(row)
            if member == "subject_party_id":
                subject_entities = self._primary_entities(table)
        parties = {
            table: rows for table, rows in seeds.items() if self._primary_entities(table) & subject_entities
        }
        return seeds, parties

    def _is_primary(self, table):
        roles = self.roles.get(table, set())
        return "primary" in roles and "reference" not in roles

    def _primary_entities(self, table):
        return {entity for entity, roles in self.bindings[table].items() if "primary" in roles}

    def _has_external_id(self, table):
        return any(field["name"] == "external_id" for field in self.entities[table].get("fields", []))

    def _external_anchor(self, ref, seeds, read):
        candidates = {
            (table, self._identity(table, row)): row for table, rows in seeds.items() for row in rows
            if self._has_external_id(table) and row.get("external_id") == ref
        }
        if not candidates:
            candidates = {
                (table, self._identity(table, row)): row for table in self.roles
                if self._is_primary(table) and self._has_external_id(table)
                for row in read(table, ("external_id",), (ref,))
            }
        require(len(candidates) == 1, "CONTENT_BLOCKED", "A case identity does not resolve to one native anchor")
        ((table, _), row), = candidates.items()
        return table, row

    def _resolve(self, table, ref, read):
        if ref is None:
            return []
        if self._has_external_id(table) and (rows := read(table, ("external_id",), (ref,))):
            return rows
        primary = _columns(self.entities[table].get("primary_key"))
        return read(table, primary, (ref,)) if len(primary) == 1 else []

    def select(self, anchors, parties, read):
        """Walk only from proven ownership. Lookup rows can supply further lookups."""
        selected = defaultdict(dict)
        agenda = deque()
        fixed = {table: {self._identity(table, row) for row in rows} for table, rows in anchors.items()}

        def admit(table, row, level):
            identity = self._identity(table, row)
            if table in fixed and identity not in fixed[table]:
                return
            previous = selected[table].get(identity)
            if previous is None or previous[0] < level:
                selected[table][identity] = level, row
                agenda.append((table, row, level))

        for table, rows in anchors.items():
            if self._is_primary(table):
                for row in rows:
                    admit(table, row, Reach.ANCHOR)
        for table, rows in parties.items():
            for row in rows:
                if self._identity(table, row) in selected.get(table, {}):
                    admit(table, row, Reach.PARTY)

        while agenda:
            table, row, level = agenda.popleft()
            for link in sorted(self.links[table], key=lambda entry: (entry.target, entry.source_key, entry.forward)):
                target = self._level(table, level, link)
                if target is None or (key := _key(row, link.source_key)) is None:
                    continue
                for match in read(link.target, link.target_key, key):
                    admit(link.target, match, target)
        return {table: [row for _, row in matches.values()] for table, matches in selected.items()}

    def _identity(self, table, row):
        primary = _columns(self.entities[table].get("primary_key"))
        key = _key(row, primary) if primary else None
        return key if key is not None else (jcs_sha256(row),)

    def _level(self, table, level, link):
        if level == Reach.LOOKUP_DETAIL:
            return None
        roles = self.roles.get(link.target, set())
        if "reference" in roles:
            return Reach.REFERENCE if link.forward else None
        if level == Reach.REFERENCE:
            return Reach.LOOKUP_DETAIL if _lookup_detail(self.bindings, table, link) else None
        if level == Reach.FORWARD_DETAIL and not link.forward:
            return None
        target = self.bindings.get(link.target, {})
        shares_entity = any(roles & OWNED for entity, roles in target.items() if entity in self.bindings[table])
        if roles & OWNED and (shares_entity or level >= Reach.ANCHOR):
            return Reach.FORWARD_DETAIL if link.forward else Reach.OWNED
        # A native record pointing to a case party can establish another
        # primary anchor. A detail or lookup cannot establish a new party.
        if level == Reach.PARTY and not link.forward and "primary" in roles:
            return Reach.ANCHOR
        return None
