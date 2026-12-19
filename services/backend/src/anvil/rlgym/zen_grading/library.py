"""Library intake: a bank's policy library plus the predicate that says when each graded rule is met.

Two inputs are read, and they give the same result:
- policy-library v1.1 (or v1.2/v1.3) plus a companion requirements file, keyed `rule_id@version`;
- policy-library v1.4, where each version may carry `requirement_check` itself.

`requirement_check` = {kind, met, when?, judged?}. when, when present, narrows applicability: the rule applies
when its condition and `when` both hold ("may accept X" applies only when X is offered). kind: case (read from the case data), record (read from the
agent's step record) or action (read from the agent's actions in the trace). met is a clause-condition.v1
predicate. judged, when present, names the part a predicate cannot settle; it goes to the LLM judge.

The version graded is the latest version of each rule that carries a requirement check. Nothing here is
written for one bank, use case or template.
"""

from dataclasses import dataclass, field

from anvil.rlgym.zen_grading import predicate as P

FORMATS_WITH_COMPANION = (
    "adi.utility.policy-library.v1",
    "adi.utility.policy-library.v1.1",
    "adi.utility.policy-library.v1.2",
    "adi.utility.policy-library.v1.3",
)
FORMAT_WITH_CHECKS = "adi.utility.policy-library.v1.4"
KINDS = ("case", "record", "action")


class IntakeError(ValueError):
    pass


@dataclass
class GradedRule:
    rule_id: str
    version: int
    title: str
    subject: str
    kind: str
    condition: dict | None  # applicability: the version's condition AND the check's `when`
    met: dict
    judged: str | None
    text: str
    process: str | None
    facts: list = field(default_factory=list)
    when: dict | None = None

    @property
    def key(self):
        return f"{self.rule_id}@{self.version}"


@dataclass
class Intake:
    library_id: str
    schema_version: str
    fact_catalog: str
    rules: list
    ungraded: list
    catalog: dict
    problems: list

    @property
    def many(self):
        return frozenset(f for f, item in self.catalog.items() if item.get("cardinality") == "many")


def read(library, catalog, requirements=None):
    """Read a library (and its companion requirements file when the format has no field for them).

    Returns an Intake. Problems that make a rule unusable are listed; the rule is left out of `rules`.
    """
    if not isinstance(library, dict) or not isinstance(library.get("rules"), list):
        raise IntakeError("This is not a policy library: it has no rules.")
    version = library.get("schema_version")
    if version not in FORMATS_WITH_COMPANION + (FORMAT_WITH_CHECKS,):
        raise IntakeError(f"Unknown policy-library format {version!r}.")
    if not isinstance(catalog, dict) or not isinstance(catalog.get("facts"), list):
        raise IntakeError("The fact catalog has no facts.")
    facts = {item["id"]: item for item in catalog["facts"]}
    pinned = f"{catalog.get('catalog_id')}@{catalog.get('version')}"
    if library.get("fact_catalog") not in (None, pinned):
        raise IntakeError(f"The library is written over {library.get('fact_catalog')}, not {pinned}.")
    companion = {}
    if version == FORMAT_WITH_CHECKS:
        if requirements:
            raise IntakeError("A v1.4 library carries its own requirement checks; send no companion file.")
    else:
        if not isinstance(requirements, dict):
            raise IntakeError("This library format has no requirement field. Add the companion requirements file.")
        companion = requirements.get("requirements", requirements)
    rules, ungraded, problems = [], [], []
    seen = set()
    for rule in library["rules"]:
        rule_id = rule.get("rule_id")
        versions = rule.get("versions") or []
        chosen = None
        for item in versions:
            check = item.get("requirement_check") if version == FORMAT_WITH_CHECKS else companion.get(
                f"{rule_id}@{item.get('version')}")
            if check is not None:
                chosen = (item, check)
        if chosen is None:
            ungraded.append(rule_id)
            continue
        item, check = chosen
        key = f"{rule_id}@{item['version']}"
        seen.add(key)
        try:
            kind = check.get("kind")
            if kind not in KINDS:
                raise P.PredicateError(f"kind must be one of {', '.join(KINDS)}")
            P.check(item.get("condition"), facts)
            P.check(check.get("when"), facts)
            if not check.get("met"):
                raise P.PredicateError("met is empty")
            P.check(check["met"], facts)
        except (P.PredicateError, AttributeError, TypeError) as error:
            problems.append({"rule": key, "problem": str(error)})
            continue
        if version != FORMAT_WITH_CHECKS and versions[-1] is not item:
            problems.append({"rule": key, "problem": "The requirement is for an older version; the latest is "
                             f"{versions[-1].get('version')}. Graded on the version it was written for."})
        applies = _both(item.get("condition"), check.get("when"))
        used = list(dict.fromkeys(P.facts_of(applies) + P.facts_of(check["met"])))
        rules.append(GradedRule(
            rule_id=rule_id, version=item["version"], title=rule.get("title", rule_id),
            subject=rule.get("subject", "case"), kind=kind, condition=applies, when=check.get("when"),
            met=check["met"], judged=check.get("judged"), text=item.get("text", ""),
            process=(rule.get("scope") or {}).get("process"), facts=used))
    for key in companion:
        if key not in seen:
            problems.append({"rule": key, "problem": "No rule version with this id in the library."})
    return Intake(library.get("library_id", ""), version, pinned, rules, ungraded, facts, problems)


def _both(condition, when):
    if not when:
        return condition
    if not condition:
        return when
    return {"all": [condition, when]}


def to_v14(library, requirements):
    """The same library as v1.4, each requirement inside its version (for Authoring to hold later)."""
    companion = requirements.get("requirements", requirements)
    out = {**library, "schema_version": FORMAT_WITH_CHECKS, "rules": []}
    for rule in library["rules"]:
        versions = []
        for item in rule.get("versions", []):
            check = companion.get(f"{rule['rule_id']}@{item.get('version')}")
            if check:
                item = {**item, "requirement_check": {k: check[k] for k in ("kind", "met", "when", "judged") if k in check}}
            versions.append(item)
        out["rules"].append({**rule, "versions": versions})
    return out
