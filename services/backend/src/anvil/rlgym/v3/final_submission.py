"""Provider-free outgoing final claims, separate from the sealed native route."""

from dataclasses import dataclass

from anvil.rlgym.common import require


@dataclass(frozen=True)
class Control:
    case_id: str
    attempt: int
    observed: str
    alternate: str

    def decision_for(self, case_id, attempt, routes, *, perturbed):
        if (case_id, attempt) != (self.case_id, self.attempt):
            return None
        require(
            tuple(routes) == (self.observed,) and self.observed != self.alternate,
            "CONTENT_BLOCKED",
            "The outcome diagnostic requires its exact, unchanged observed route",
        )
        return self.alternate if perturbed else self.observed


def capture(decision, observed_routes):
    require(
        isinstance(decision, str)
        and bool(decision)
        and len(observed_routes) == 1
        and isinstance(observed_routes[0], str)
        and bool(observed_routes[0]),
        "CONTENT_BLOCKED",
        "A terminal claim requires one completed native route",
    )
    return {
        "decision": decision,
        "routes": list(observed_routes),
        "rationale": "Scripted procedure",
        "clauses": [],
    }
