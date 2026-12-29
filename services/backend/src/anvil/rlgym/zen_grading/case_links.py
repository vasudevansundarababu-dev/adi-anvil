"""Project canonical foreign keys over rows already admitted to one grading case."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from anvil.rlgym.zen_grading.fact_expr import OPS
from anvil.rlgym.zen_grading.facts import _case_source
from anvil.rlgym.zen_grading.run_facts import _table_aliases

MAX_LINK_DEPTH = 4
_MULTI_OPERAND = {
    "and", "or", "if", "eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "overlaps", "contains",
    "add", "sub", "mul", "div", "days_between", "hours_between", "months_between", "years_between",
    "business_days_between", "coalesce", "after", "name_relation", "name_score", "starts_with", "distance_miles",
}
_ROW_OPERANDS = {
    "sum_of": ("value",), "any": ("test",), "all": ("test",), "count_if": ("test",), "max_group_sum": ("value",),
}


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


def _projection_links(model, unique_keys):
    entities = {f"{row['schema']}.{row['table']}": row for row in model["entities"]}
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
        allowed = {
            link for link in group
            if link.forward or not ({table, link.target} & references) or (table, link) in lookup_details
        }
        # Two different foreign keys to the same table cannot share one alias.
        counts = Counter(link.target for link in allowed)
        links[table] = sorted(
            (link for link in allowed if counts[link.target] == 1), key=lambda link: link.target,
        )
    return entities, links, lookup_details


def attach(records, model, *, unique_keys=None, depth=2):
    return project(records, model, unique_keys=unique_keys, depth=depth)[0]


def project(records, model, *, unique_keys=None, depth=2, code_text=None):
    """Attach objects or lists under the ER aliases, preserving each original row.

    Input tables use qualified names. The caller selects case membership before
    calling this function. Unique keys beyond the model's primary keys can be
    supplied by the pinned tenant's schema.
    """
    entities, links, lookup_details = _projection_links(model, unique_keys)
    aliases = _table_aliases(entities | {table: None for table in records if "." in table})
    by_table = defaultdict(list)
    for alias, table in aliases.items():
        by_table[table].append(alias)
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

    used = False
    depth = max(0, min(depth, MAX_LINK_DEPTH))

    def expand(table, row, remaining, expanded):
        nonlocal used
        # Only the served copy uses text. Match links against the native keys.
        output = code_text.row(table, row) if code_text is not None else dict(row)
        # Reaching a table again can expose the linked row's own fields, but
        # neither that row nor a different row from the table expands again.
        if not remaining or table in expanded:
            return output
        expanded = expanded | {table}
        for link in links.get(table, ()):
            # A raw column wins when it has the same name as a link alias.
            names = [alias for alias in by_table[link.target] if alias not in output]
            if not names:
                continue
            matches = indexes[link.target, link.target_key].get(_key(row, link.source_key), [])
            used = used or bool(matches)
            next_depth = 0 if (table, link) in lookup_details else remaining - 1
            if link.many:
                value = [expand(link.target, target, next_depth, expanded) for target in matches]
            elif len(matches) > 1:
                raise ValueError(f"Duplicate target key in {link.target}")
            else:
                value = expand(link.target, matches[0], next_depth, expanded) if matches else None
            for alias in names:
                output.setdefault(alias, value)
        return output

    projected = {
        table: [expand(table, row, depth, frozenset()) for row in rows]
        for table, rows in records.items()
        if table in entities
    }
    served = records
    if code_text is not None:
        served = {
            table: [code_text.row(table, row) for row in rows] if table in code_text.columns else rows
            for table, rows in records.items()
        }
    return {
        **served,
        **{alias: projected.get(table, served[table]) for alias, table in aliases.items() if table in served},
    }, used


def _value_paths(path, where):
    collection, _, field = path.partition(".")
    yield collection, field
    yield from ((collection, key) for key in where or {})


def _expression_paths(node, collection=None):
    if not isinstance(node, Mapping):
        return
    op = next((key for key in node if key in OPS), None)
    if op == "values":
        path = str(node[op])
        yield from _value_paths(path, node.get("where"))
        yield from _expression_paths(node.get("test"), path.partition(".")[0])
    elif op == "rows":
        collection = node[op]
        yield from ((collection, key) for key in node.get("where") or {})
        yield from _expression_paths(node.get("test"), collection)
    elif op == "field":
        yield collection, str(node[op])
    elif op in _ROW_OPERANDS:
        rows = node[op]
        yield from _expression_paths(rows, collection)
        row_collection = rows.get("rows") if isinstance(rows, Mapping) else None
        for key in _ROW_OPERANDS[op]:
            yield from _expression_paths(node.get(key), row_collection)
        if op == "max_group_sum":
            for operand in node.get("by") or ():
                yield from _expression_paths(operand, row_collection)
    elif op == "first_match":
        for condition, result in node[op]:
            yield from _expression_paths(condition, collection)
            yield from _expression_paths(result, collection)
        yield from _expression_paths(node.get("otherwise"), collection)
    elif op in _MULTI_OPERAND:
        for operand in node[op]:
            yield from _expression_paths(operand, collection)
        if op == "name_relation":
            yield from _expression_paths(node.get("former"), collection)
    elif op not in (None, "const", "setup"):
        yield from _expression_paths(node[op], collection)


def _record_paths(entry):
    source = _case_source(entry)
    if source == "expr":
        yield from _expression_paths(entry.get("expr"))
    elif source == "zen_script":
        for expression in entry["compute"]["inputs"].values():
            yield from _expression_paths(expression)
    elif source == "field":
        yield from _value_paths(entry["path"], entry.get("where"))
    elif source == "derivation":
        params = entry.get("parameters") or {}
        for path in entry.get("inputs") or ():
            yield from _value_paths(path, params.get("where"))
            yield from _value_paths(path, params.get("where_to"))
    elif source == "path":
        start = entry["source"]
        if "value" not in start:
            yield from _value_paths(start["path"], start.get("where"))
        target = entry.get("target")
        if isinstance(target, Mapping):
            yield from _value_paths(f"{target['collection']}.{target['key']}", target.get("where"))


def path_depth(facts, model, *, unique_keys=None):
    """Count consecutive canonical link aliases in paths the evaluator reads."""
    entities, links, lookup_details = _projection_links(model, unique_keys)
    aliases = _table_aliases(entities)
    targets = {table: {link.target for link in group} for table, group in links.items()}
    terminal = {(table, link.target) for table, link in lookup_details}
    depth = 0
    for entry in facts.values():
        for collection, field in _record_paths(entry):
            starts = targets if collection is None else (aliases.get(collection),)
            path = [aliases.get(segment) for segment in field.split(".", MAX_LINK_DEPTH)]
            for table in starts:
                expanded = {table}
                for hops, target in enumerate(path[:MAX_LINK_DEPTH], 1):
                    if target not in targets.get(table, ()):
                        break
                    depth = max(depth, hops)
                    if depth == MAX_LINK_DEPTH:
                        return depth
                    if target in expanded or (table, target) in terminal:
                        break
                    expanded.add(target)
                    table = target
    return depth
