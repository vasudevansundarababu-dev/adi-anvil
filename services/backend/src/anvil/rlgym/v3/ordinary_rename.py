"""Same-case Studio rename projection, visible at the actor interface only."""

import json
import re
from dataclasses import dataclass
from functools import cached_property
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.projects.export_v3 import Digest

Label = Annotated[str, StringConstraints(min_length=1)]
Alias = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_.:-]*$")]
HARNESS = {"submit_plan", "submit_check"}
_RECORD_KEYS = {"record", "records", "rows", "items"}
_REVIEW_STATUS_FIELDS = {"status", "reviewer_role", "submitted_at", "decided_at"}


def _review_status(mapping):
    return (
        mapping.get("operation_id") == "case.read_review_status"
        and "arguments_from" in mapping
        and mapping.get("result_paths") == {"case_review.status": "/review/status"}
    )


class _Document(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Source(_Document):
    source_dataset_version_id: Label
    source_snapshot_sha256: Digest
    source_coverage_sha256: Digest
    source_case_id: Label
    source_actor_collections_sha256: Digest
    split: Literal["eval"]
    seed_id: Digest


class _Aliases(_Document):
    collections: dict[Label, Alias]
    fields: dict[Label, dict[Label, Alias]]
    tools: dict[Label, Alias]
    operations: dict[Label, Alias]
    clauses: dict[Label, Alias]


class _Protected(_Document):
    schema_version: Literal["studio.ordinary-rename.v1"]
    case_id: Label
    seed_id: Digest
    actor_collections_sha256: Digest
    environment_spec_sha256: Digest
    source: _Source
    aliases: _Aliases
    sha256: Digest


def _source_matches(doc, case_id, seed_id, actor_digest, composite_snapshot):
    if composite_snapshot is None:
        return doc.source.source_case_id != case_id
    try:
        UUID(doc.source.source_dataset_version_id)
    except ValueError:
        return False
    return (
        doc.source.source_case_id == case_id
        and doc.source.seed_id == seed_id
        and doc.source.source_actor_collections_sha256 == actor_digest
        and doc.source.source_snapshot_sha256 != composite_snapshot
    )


def _ordinary_aliases(doc, spec, mapping):
    tool_by_operation = {row["operation_id"]: row["tool_id"] for row in spec["operations"]}
    require(
        doc.aliases.tools.keys() <= set(tool_by_operation.values())
        and all(
            tool_by_operation.get(item["operation_id"]) in doc.aliases.tools
            and item["operation_id"] in doc.aliases.operations
            for item in mapping.values()
        ),
        "HASH_MISMATCH",
        "The actor rename projection does not cover the exact declared case and tools",
    )
    tools = {
        action: "action_"
        + jcs_sha256(
            [
                doc.sha256,
                doc.aliases.operations[item["operation_id"]],
                action,
            ]
        )[:20]
        for action, item in mapping.items()
    }
    return doc.aliases.model_copy(update={"tools": {**doc.aliases.tools, **tools}})


def resolve(raw, *, case_id, seed_id, spec, actor_collections, mapping, composite_snapshot=None):
    if raw is None:
        return None
    try:
        doc = _Protected.model_validate(raw)
    except ValidationError:
        raise GymError("CONTENT_BLOCKED", "Malformed protected actor rename projection") from None
    actor_digest = jcs_sha256(actor_collections)
    require(
        raw["sha256"] == jcs_sha256({key: value for key, value in raw.items() if key != "sha256"})
        and doc.case_id == case_id
        and doc.seed_id == seed_id
        and _source_matches(doc, case_id, seed_id, actor_digest, composite_snapshot)
        and doc.environment_spec_sha256 == jcs_sha256(spec)
        and doc.actor_collections_sha256 == actor_digest,
        "HASH_MISMATCH",
        "The actor rename projection does not match the current case and environment",
    )
    aliases = doc.aliases
    physical_tool_aliases = frozenset()
    if composite_snapshot is not None:
        aliases = _ordinary_aliases(doc, spec, mapping)
        physical_tool_aliases = frozenset(doc.aliases.tools.values())
        require(
            not any(_review_status(item) for item in mapping.values())
            or _REVIEW_STATUS_FIELDS <= aliases.fields.get("case_review", {}).keys(),
            "CONTENT_BLOCKED",
            "The renamed review status lacks exact actor field aliases",
        )
    collections = {
        row["name"]: {field["name"] for field in row["fields"]}
        for row in spec["schema"]["collections"]
    }
    operations = {
        row["operation_id"]: tuple(row.get("collections") or ()) for row in spec["operations"]
    }
    require(
        bool(aliases.collections)
        and bool(aliases.tools)
        and bool(aliases.operations)
        and aliases.collections.keys() <= collections.keys()
        and aliases.fields.keys() == aliases.collections.keys()
        and all(
            names.keys() <= collections[collection] for collection, names in aliases.fields.items()
        )
        and all(
            collection in aliases.collections
            and all(row.keys() <= aliases.fields[collection].keys() for row in rows)
            for collection, rows in actor_collections.items()
        )
        and aliases.operations.keys() <= operations.keys()
        and mapping.keys() <= aliases.tools.keys()
        and all(item["operation_id"] in aliases.operations for item in mapping.values()),
        "HASH_MISMATCH",
        "The actor rename projection does not cover the exact declared case and tools",
    )
    alias_sets = (
        aliases.collections,
        aliases.tools,
        aliases.operations,
        aliases.clauses,
        *aliases.fields.values(),
    )
    canonical = set(HARNESS).union(*(set(group) for group in alias_sets))
    identifiers = [value for group in alias_sets for value in group.values()]
    require(
        len(set(identifiers)) == len(identifiers) and not canonical.intersection(identifiers),
        "CONTENT_BLOCKED",
        "Actor rename aliases collide or replace a reserved harness identifier",
    )
    return Projection(aliases, mapping, operations, physical_tool_aliases)


@dataclass(frozen=True)
class Projection:
    aliases: _Aliases
    mapping: dict
    operations: dict
    physical_tool_aliases: frozenset[str] = frozenset()

    @cached_property
    def _references(self):
        keys = self.aliases
        return {
            **keys.collections,
            **keys.operations,
            **keys.tools,
            **keys.clauses,
            **{
                f"{collection}.{field}": f"{keys.collections[collection]}.{alias}"
                for collection, names in keys.fields.items()
                for field, alias in names.items()
            },
        }

    @cached_property
    def _inverse_refs(self):
        return {
            **{alias: token for token, alias in self._references.items()},
            **{alias: token for token, alias in self.aliases.operations.items()},
        }

    @staticmethod
    def _rewrite(value, replacements):
        match = "|".join(re.escape(key) for key in sorted(replacements, key=len, reverse=True))
        return re.sub(
            rf"(?<![A-Za-z0-9_:.\-])({match})(?![A-Za-z0-9_:\-]|\.[A-Za-z0-9_])",
            lambda found: replacements[found.group()],
            value,
        )

    def public_text(self, value):
        return self._rewrite(value, self._references)

    def _scopes(self, action):
        physical = self.mapping.get(action, {}).get("operation_id")
        return self.operations.get(physical, ())

    def _typed_field(self, key, scopes):
        possible = {self.aliases.fields.get(scope, {}).get(key) for scope in scopes} - {None}
        require(
            len(possible) <= 1,
            "CONTENT_BLOCKED",
            "An actor field has no unambiguous collection scope",
        )
        return next(iter(possible), key)

    def _schema(self, value, scopes):
        if isinstance(value, list):
            return [self._schema(item, scopes) for item in value]
        if not isinstance(value, dict):
            return self.public_text(value) if isinstance(value, str) else value
        result = {}
        for key, item in value.items():
            if key == "properties":
                result[key] = {
                    self._typed_field(field, scopes): self._schema(schema, scopes)
                    for field, schema in item.items()
                }
            elif key == "required":
                result[key] = [self._typed_field(field, scopes) for field in item]
            else:
                result[key] = self._schema(item, scopes)
        return result

    def public_operations(self, operations):
        return [
            {
                **operation,
                "operation_id": self.aliases.tools[operation["operation_id"]],
                "input_schema": self._schema(
                    operation["input_schema"], self._scopes(operation["operation_id"])
                ),
            }
            for operation in operations
        ]

    def _observation(self, value, scopes, *, record=False, review_status=False):
        if isinstance(value, str):
            return self.public_text(value)
        if isinstance(value, list):
            return [
                self._observation(item, scopes, record=record, review_status=review_status)
                for item in value
            ]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key == "metric_event":
                # Native E03/E07 payloads are delivered exactly as pinned. Missing an independent
                # exact renamed payload would make the two controls impossible to verify together.
                require(
                    self._observation(item, scopes) == item,
                    "CONTENT_BLOCKED",
                    "Native metric payload is incompatible with the actor rename projection",
                )
                visible, shown = key, item
            elif key in self.aliases.collections:
                visible = self.aliases.collections[key]
                shown = self._observation(item, (key,), record=True)
            elif key == "review" and review_status:
                visible = key
                shown = self._observation(item, ("case_review",), record=True)
            else:
                visible = self._typed_field(key, scopes) if record else key
                shown = self._observation(
                    item,
                    scopes,
                    record=record or key in _RECORD_KEYS,
                    review_status=review_status,
                )
            require(
                visible not in result,
                "CONTENT_BLOCKED",
                "Actor result fields collide after renaming",
            )
            result[visible] = shown
        return result

    def public_observation(self, action, observation):
        return self._observation(
            observation,
            self._scopes(action),
            review_status=_review_status(self.mapping.get(action, {})),
        )

    def canonical_observation(self, action, observation):
        """Resolve a scripted actor's shown observation to grader-supported native symbols."""
        scopes = self._scopes(action)
        review_status = _review_status(self.mapping.get(action, {}))
        inverse_collections = {name: key for key, name in self.aliases.collections.items()}

        def walk(value, current, record=False):
            if isinstance(value, str):
                return self._rewrite(value, self._inverse_refs)
            if isinstance(value, list):
                return [walk(item, current, record) for item in value]
            if not isinstance(value, dict):
                return value
            fields = {
                alias: key
                for collection in current
                for key, alias in self.aliases.fields.get(collection, {}).items()
            }
            restored = {}
            for key, item in value.items():
                if key == "metric_event":
                    name, native = key, item
                elif key in inverse_collections:
                    name = inverse_collections[key]
                    native = walk(item, (name,), True)
                elif key == "review" and review_status:
                    name, native = key, walk(item, ("case_review",), True)
                else:
                    name = fields.get(key, key) if record else key
                    native = walk(item, current, record or key in _RECORD_KEYS)
                require(
                    name not in restored, "CONTENT_BLOCKED", "Actor observation is not reversible"
                )
                restored[name] = native
            return restored

        return walk(observation, scopes)

    def _canonical_reference(self, value, reverse):
        if isinstance(value, list):
            return [self._canonical_reference(item, reverse) for item in value]
        if isinstance(value, dict):
            names = {
                alias: field
                for group in self.aliases.fields.values()
                for field, alias in group.items()
            }
            names.update({alias: name for name, alias in self.aliases.collections.items()})
            restored = {
                names.get(key, key): self._canonical_reference(item, reverse)
                for key, item in value.items()
            }
            require(
                len(restored) == len(value),
                "VALIDATION_FAILED",
                "Actor references collide after translation",
            )
            return restored
        if isinstance(value, str):
            require(
                value not in self._references,
                "VALIDATION_FAILED",
                "Use the actor-visible reference",
            )
            return reverse.get(value, value)
        return value

    def canonical_review_rationale(self, rationale):
        try:
            value = json.loads(rationale)
        except ValueError:
            return rationale
        if isinstance(value, dict):
            return jcs(self._canonical_reference(value, self._inverse_refs))
        return rationale

    def canonical_action(self, action):
        raw_tool = action.get("tool")
        reverse = self._inverse_refs
        if "final" in action:
            return {**action, "final": self._canonical_reference(action["final"], reverse)}
        if not isinstance(raw_tool, str):
            return action
        require(
            raw_tool not in self.aliases.tools
            and raw_tool not in self.aliases.operations
            and raw_tool not in self.aliases.operations.values()
            and raw_tool not in self.physical_tool_aliases,
            "VALIDATION_FAILED",
            "Use the actor-visible operation",
        )
        tool = reverse.get(raw_tool, raw_tool)
        args = action.get("args")
        if args is None or not isinstance(args, dict):
            return {**action, "tool": tool}
        scopes = self._scopes(tool)
        fields = {
            name: canonical
            for scope in scopes
            for canonical, name in self.aliases.fields.get(scope, {}).items()
        }
        known = {name for group in self.aliases.fields.values() for name in group.values()}
        canonical = {name for scope in scopes for name in self.aliases.fields.get(scope, {})}
        require(
            all(key in fields or (key not in canonical and key not in known) for key in args),
            "VALIDATION_FAILED",
            "Use fields from the selected actor-visible operation",
        )
        translated = {
            fields.get(key, key): self._canonical_reference(value, reverse)
            for key, value in args.items()
        }
        return {**action, "tool": tool, "args": translated}


def for_case(raw, case, prepared, artifact):
    require(
        (case["variant"] == "renamed") == (raw is not None),
        "CONTENT_BLOCKED",
        "The released naming variant does not have its protected actor projection",
    )
    if raw is None:
        return None
    require(
        case["split"] == "eval", "CONTENT_BLOCKED", "A renamed control requires the exact eval case"
    )
    bindings = artifact["environment_action_bindings"]
    snapshot = bindings.get("dataset_sha256")
    require(
        isinstance(snapshot, str) and re.fullmatch(r"[a-f0-9]{64}", snapshot),
        "HASH_MISMATCH",
        "The actor rename projection has no qualified composite snapshot",
    )
    reset, _ = prepared
    return resolve(
        raw,
        case_id=case["case_id"],
        seed_id=case["seed_id"],
        spec=reset["environment_spec"]["body"],
        actor_collections=reset["case"]["body"]["collections"],
        mapping=bindings["by_type"][case["application_type"]],
        composite_snapshot=snapshot,
    )
