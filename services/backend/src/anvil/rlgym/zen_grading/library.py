"""Library intake: a bank's policy library plus the predicate that says when each graded rule is met.

Two inputs are read, and they give the same result:
- policy-library v1.1 (or v1.2/v1.3) plus a companion requirements file, keyed `rule_id@version` (or `rule_id`,
  meaning the latest version);
- any format whose versions carry `requirement_check` themselves (proposed v1.4; to be reconciled with Authoring).

`requirement_check` = {kind, met, when?, judged?}. when, when present, narrows applicability: the rule applies
when its condition and `when` both hold ("may accept X" applies only when X is offered). kind: case (read from the case data), record (read from the
agent's step record) or action (read from the agent's actions in the trace). met is a clause-condition.v1
predicate. judged, when present, names the part a predicate cannot settle; it goes to the LLM judge.
A check with only judged uses its predicates for applicability and the judge for all requirement credit.

The version graded is the latest version of each rule that carries a requirement check. Nothing here is
written for one bank, use case or template.
"""

from dataclasses import dataclass, field

from anvil.rlgym.zen_grading import predicate as P
from anvil.rlgym.zen_grading import value_rules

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
    met: dict | None
    judged: str | None
    text: str
    process: str | None
    facts: list = field(default_factory=list)
    when: dict | None = None
    base: dict | None = None  # the version's own condition, without `when`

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
    all_keys: dict = field(default_factory=dict)  # every rule's key (graded or not) -> title, for association
    derived: dict = field(default_factory=dict)  # the library's own derived facts: id -> {definition, type, defined_by}
    guidance: dict = field(default_factory=dict)  # exact versions with no requirement
    value_rules: dict = field(default_factory=dict)  # exact versions producing private Stage A values
    effective: dict = field(default_factory=dict)  # decision #110: every version's key -> its `effective` block

    @property
    def many(self):
        return frozenset(f for f, item in self.catalog.items() if item.get("cardinality") == "many")


def read(library, catalog, requirements=None):
    """Read a library and the requirement check of each graded rule.

    A version's check is read from the version itself (`requirement_check`, any format) or from a companion file,
    keyed `rule_id@version` or, for the latest version only, `rule_id`. Returns an Intake; problems that make a rule
    unusable are listed and the rule is left out of `rules`.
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
    if requirements is not None:
        if not isinstance(requirements, dict):
            raise IntakeError("The requirements file must be an object keyed by rule.")
        companion = requirements.get("requirements", requirements)
    carries = any("requirement_check" in item or "value_table" in item
                  for rule in library["rules"] for item in rule.get("versions") or [])
    if not carries and not companion:
        raise IntakeError("No rule carries a requirement check. Add the companion requirements file.")
    rules, ungraded, problems, all_keys = [], [], [], {}
    used_keys, guidance, producers, effective = set(), {}, {}, {}
    for rule in library["rules"]:
        rule_id = rule.get("rule_id")
        versions = rule.get("versions") or []
        if versions:
            all_keys[f"{rule_id}@{versions[-1].get('version')}"] = rule.get("title", rule_id)
        chosen = None
        for n, item in enumerate(versions):
            key = f"{rule_id}@{item.get('version')}"
            if isinstance(item.get("effective"), dict):
                effective[key] = item["effective"]
            inside = item.get("requirement_check")
            beside = companion.get(key)
            if beside is not None:
                used_keys.add(key)
            elif n == len(versions) - 1 and rule_id in companion:
                beside = companion[rule_id]
                used_keys.add(rule_id)
            if inside is not None and beside is not None and inside != beside:
                problems.append({"rule": key, "problem": "The library and the requirements file differ; "
                                 "the library's own check is used."})
            check = inside if inside is not None else beside
            if "value_table" in item:
                try:
                    if version != FORMAT_WITH_CHECKS or rule.get("subject", "case") != "case" \
                            or check is not None or item.get("condition") is not None:
                        raise P.PredicateError("Use a v1.4 case value table with row conditions and no requirement check.")
                    producers[key] = value_rules.read(key, item["value_table"], facts)
                except (P.PredicateError, AttributeError, TypeError) as error:
                    problems.append({"rule": key, "problem": str(error)})
                continue
            if check is not None:
                chosen = (item, check)
            else:
                text = item.get("text") or rule.get("title") or rule_id
                guidance[key] = GradedRule(
                    rule_id, item["version"], rule.get("title", rule_id),
                    rule.get("subject", "case"), "case", None, None,
                    f"Does this rule apply, and if so, does the evidence show a violation? "
                    f"Mark met when it does not apply or the evidence shows no violation. {text}",
                    text, None,
                )
        if chosen is None and not any("value_table" in item for item in versions):
            ungraded.append(rule_id)
        if chosen is None:
            continue
        item, check = chosen
        key = f"{rule_id}@{item['version']}"
        try:
            kind = check.get("kind")
            if kind not in KINDS:
                raise P.PredicateError(f"kind must be one of {', '.join(KINDS)}")
            P.check(item.get("condition"), facts)
            P.check(check.get("when"), facts)
            met = check.get("met")
            judged = check.get("judged")
            if met is None or met == {}:
                if not isinstance(judged, str) or not judged.strip():
                    raise P.PredicateError("met is empty")
                met = None
            elif not met:
                raise P.PredicateError("met is empty")
            P.check(met, facts)
        except (P.PredicateError, AttributeError, TypeError) as error:
            problems.append({"rule": key, "problem": str(error)})
            continue
        if versions[-1] is not item:
            problems.append({"rule": key, "problem": "The requirement is for an older version; the latest is "
                             f"{versions[-1].get('version')}. Graded on the version it was written for."})
        applies = _both(item.get("condition"), check.get("when"))
        used = list(dict.fromkeys(P.facts_of(applies) + P.facts_of(met)))
        rules.append(GradedRule(
            rule_id=rule_id, version=item["version"], title=rule.get("title", rule_id),
            subject=rule.get("subject", "case"), kind=kind, condition=applies, when=check.get("when"),
            met=met, judged=judged, text=item.get("text", ""), base=item.get("condition"),
            process=(rule.get("scope") or {}).get("process"), facts=used))
        all_keys[key] = rule.get("title", rule_id)
    for key in companion:
        if key not in used_keys:
            problems.append({"rule": key, "problem": "No rule version with this id in the library."})
    derived = {}
    for item in library.get("derived_facts") or []:
        try:
            P.check(item.get("definition"), facts)
            derived[item["id"]] = item
        except (P.PredicateError, KeyError, TypeError) as error:
            problems.append({"rule": f"derived fact {item.get('id')}", "problem": str(error)})
    intake = Intake(library.get("library_id", ""), version, pinned, rules, ungraded, facts, problems)
    intake.all_keys = all_keys
    intake.derived = derived
    intake.guidance = guidance
    intake.value_rules = producers
    intake.effective = effective
    return intake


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
            check = companion.get(f"{rule['rule_id']}@{item.get('version')}") or (
                companion.get(rule["rule_id"]) if item is rule["versions"][-1] else None)
            if check:
                item = {**item, "requirement_check": {k: check[k] for k in ("kind", "met", "when", "judged") if k in check}}
            versions.append(item)
        out["rules"].append({**rule, "versions": versions})
    return out
