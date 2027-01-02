"""Party role names, one place for rule.run, the case answer and the grader (decision #114.1).

A case's records name a party's role in the bank's own words (for example "primary" or "joint"); the rule service, the
answer's party and the grader name the same role in the RL Gym's words ("applicant", "joint_owner"). The two name the
same role, so each side reads the other's name through this table. A rule table keeps the words it was compiled with:
rule.run fills its `party_role` input with the table's own name for the party's role."""

PARTY_ROLES = frozenset(
    {"applicant", "joint_owner", "custodian", "minor", "beneficial_owner", "business", "case"}
)
ROLE_ALIASES = {"primary": "applicant", "joint": "joint_owner"}


def canonical(role):
    """The RL Gym's name for a role named either way; anything else unchanged."""
    return ROLE_ALIASES.get(role, role) if isinstance(role, str) else role


def same(left, right):
    """Two role names name the same role."""
    return isinstance(left, str) and isinstance(right, str) and canonical(left) == canonical(right)


def table_value(role, allowed):
    """The name a rule table uses for this role: the one of the fact's allowed values that names the same role, else
    the role as given (a table with no listed values, or one that uses the RL Gym's own words)."""
    if role in (allowed or ()):
        return role
    return next((value for value in allowed or () if same(value, role)), role)
