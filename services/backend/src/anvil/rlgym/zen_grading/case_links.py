"""Project canonical foreign keys over rows already admitted to one grading case."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from anvil.rlgym.zen_grading.run_facts import _table_aliases


@dataclass(frozen=True)
class _Link:
    source_key: tuple[str, ...]
    target: str
    target_key: tuple[str, ...]
    many: bool
    forward: bool


def _columns(value):
    return (value,) if isinstance(value, str) else tuple(value or ())


def _key(row, columns):
    values = tuple(row.get(column) for column in columns)
    return values if all(value is not None for value in values) else None


def _links(entities, unique_keys):
    links = defaultdict(set)
    for source, entity in entities.items():
        for fk in entity.get("foreign_keys", []):
            target = fk["table"]
            if target not in entities:
                continue
            source_key, target_key = _columns(fk["columns"]), _columns(fk["target_columns"])
            if not source_key or len(source_key) != len(target_key):
                raise ValueError("Invalid canonical foreign key")
            links[source].add(_Link(source_key, target, target_key, False, True))
            one = any(set(source_key) == set(key) for key in unique_keys.get(source, ())) or (
                set(_columns(entity.get("primary_key"))) == set(source_key)
            )
            links[target].add(_Link(target_key, source, source_key, not one, False))
    return links


def _graph_bindings(model, entities):
    bindings = defaultdict(dict)
    for entry in model.get("graph_bindings", []):
        table = f"{entry['schema']}.{entry['table']}"
        if table in entities:
            bindings[table].setdefault(entry["data_entity_id"], set()).add(entry["role"])
    return bindings


def _lookup_detail(bindings, table, link):
    if link.forward:
        return False
    target = bindings.get(link.target, {})
    # Only a detail table of this lookup entity may be read in reverse.
    # A table with another binding could also contain case-owned rows.
    return bool(target) and all(
        roles == {"detail"} and "reference" in bindings.get(table, {}).get(entity, ())
        for entity, roles in target.items()
    )


def attach(records, model, *, unique_keys=None, depth=2):
    return project(records, model, unique_keys=unique_keys, depth=depth)[0]


def project(records, model, *, unique_keys=None, depth=2):
    """Attach objects or lists under the ER aliases, preserving each original row.

    Input tables use qualified names. The caller selects case membership before
    calling this function. Unique keys beyond the model's primary keys can be
    supplied by the pinned tenant's schema. Depth limits expansion for dotted
    paths in a model with cycles.
    """
    entities = {f"{row['schema']}.{row['table']}": row for row in model["entities"]}
    aliases = _table_aliases(entities | {table: None for table in records if "." in table})
    by_table = defaultdict(list)
    for alias, table in aliases.items():
        by_table[table].append(alias)
    links = _links(entities, unique_keys or {})
    bindings = _graph_bindings(model, entities)
    lookup_details = {
        (table, link) for table, group in links.items() for link in group if _lookup_detail(bindings, table, link)
    }
    references = {
        f"{binding['schema']}.{binding['table']}" for binding in model.get("graph_bindings", [])
        if binding["role"] == "reference"
    }
    for table, group in links.items():
        links[table] = {
            link for link in group
            if link.forward or not ({table, link.target} & references) or (table, link) in lookup_details
        }
    indexes = {}
    for group in links.values():
        for link in group:
            identity = (link.target, link.target_key)
            if identity in indexes:
                continue
            matched = defaultdict(list)
            for row in records.get(link.target, []):
                if (key := _key(row, link.target_key)) is not None:
                    matched[key].append(row)
            indexes[identity] = matched

    # Multiple different foreign keys between the same pair cannot share one
    # alias. An alias collision with a column likewise keeps the raw column.
    by_alias = {}
    for table, group in links.items():
        counts = Counter(link.target for link in group)
        by_alias[table] = sorted(
            ((link, by_table[link.target]) for link in group if counts[link.target] == 1),
            key=lambda entry: entry[0].target,
        )

    used = False

    def expand(table, row, remaining):
        nonlocal used
        output = dict(row)
        if not remaining:
            return output
        for link, names in by_alias.get(table, []):
            names = [alias for alias in names if alias not in output]
            if not names:
                continue
            matches = indexes[link.target, link.target_key].get(_key(row, link.source_key), [])
            used = used or bool(matches)
            next_depth = 0 if (table, link) in lookup_details else remaining - 1
            if link.many:
                value = [expand(link.target, target, next_depth) for target in matches]
            elif len(matches) > 1:
                raise ValueError(f"Duplicate target key in {link.target}")
            else:
                value = expand(link.target, matches[0], next_depth) if matches else None
            for alias in names:
                output.setdefault(alias, value)
        return output

    projected = {
        table: [expand(table, row, max(0, depth)) for row in rows]
        for table, rows in records.items()
        if table in entities
    }
    return {
        **records,
        **{alias: projected.get(table, records[table]) for alias, table in aliases.items() if table in records},
    }, used


def path_depth(value):
    """The number of linked rows a fact map's longest field path can traverse."""
    if isinstance(value, str):
        return value.count(".")
    if isinstance(value, Mapping):
        return max((path_depth(item) for item in (*value.keys(), *value.values())), default=0)
    if isinstance(value, (list, tuple)):
        return max(map(path_depth, value), default=0)
    return 0
