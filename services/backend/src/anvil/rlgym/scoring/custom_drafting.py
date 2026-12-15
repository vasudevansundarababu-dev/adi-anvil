"""In-app model calls that draft a custom evaluator (EVALS-DESIGN section 5; principle 22).

Four separate calls, each with only what it may see:
- card: from the eval need (the step's result kind, the parts other evaluators already check, the fields it reads);
- code: from the card;
- explanation: a second model reads the card and the code, explains the code step by step and flags any step that
  differs from the card;
- examples and planted faults: a separate call that sees the card only, never the code.

The route is the one Authoring uses: Gemini on Vertex AI in the owner's Google Cloud project, through his existing
Google sign-in (application default credentials). No key is created or read here.
"""

import json
import os
import re
import urllib.error
import urllib.request

from anvil.rlgym.common import GymError
from anvil.rlgym.scoring import custom_code

ROLES = ("card", "code", "explain", "examples")
DEFAULT_MODELS = {
    "card": "gemini-3.8-flash",
    "code": "gemini-3.8-flash",
    "explain": "gemini-3.8-flash",
    "examples": "gemini-3.8-flash",
}

RULES = (
    "Write for any bank and any procedure: never name a bank, a customer, a use case or a template, and never put "
    "a bank's thresholds, amounts, periods or lists into the card, the code or its constants. Bank values reach the "
    "evaluator only as inputs from the project's Setup; the right answer for a case reaches it only as the case "
    "reference made in the RL Gym."
)
RESULT_SHAPE = (
    'evaluate returns {"passed": true|false, "expected": <the reference it compared>, "actual": <what the agent '
    'gave>, "reason": "<one plain sentence>", "parts": {}} and may add "answer_credit": a number from 0 to 1 for '
    "partly right answers. parts stays {}: evidence, rule, performed, order and authority are scored by other "
    "evaluators. A missing or malformed agent answer is a fail with a reason, never an exception."
)


def _json(text):
    text = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    return json.loads(fenced.group(1) if fenced else text)


class VertexGemini:
    """Gemini generateContent on Vertex AI with the signed-in Google account's application default credentials."""

    def __init__(self, model, project, location, token=None, opener=None):
        self.model, self.project, self.location = model, project, location
        self._token, self._open = token, opener or urllib.request.urlopen

    def name(self):
        return f"vertex:{self.location}/{self.model}"

    def _bearer(self):
        if self._token:
            return self._token()
        import google.auth
        import google.auth.exceptions
        import google.auth.transport.requests

        try:
            credentials, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            credentials.refresh(google.auth.transport.requests.Request())
        except google.auth.exceptions.GoogleAuthError:
            raise GymError(
                "CONFLICT",
                "The Google sign-in used for Vertex AI on this machine needs renewing by its owner "
                "(gcloud auth application-default login).",
            ) from None
        return credentials.token

    def complete(self, system, user):
        host = (
            "https://aiplatform.googleapis.com"
            if self.location == "global"
            else f"https://{self.location}-aiplatform.googleapis.com"
        )
        url = (
            f"{host}/v1/projects/{self.project}/locations/{self.location}/publishers/google/models/"
            f"{self.model}:generateContent"
        )
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "maxOutputTokens": 16384,
            },
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={
                "authorization": f"Bearer {self._bearer()}",
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            with self._open(request, timeout=240) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as error:
            raise GymError(
                "UPSTREAM_FAILED", f"The drafting model refused ({error.code})."
            ) from None
        except (urllib.error.URLError, TimeoutError):
            raise GymError("UPSTREAM_FAILED", "The drafting model did not answer.") from None
        candidate = (payload.get("candidates") or [{}])[0]
        if candidate.get("finishReason") not in (None, "STOP", "FINISH_REASON_UNSPECIFIED"):
            raise GymError(
                "UPSTREAM_FAILED", f"The drafting model stopped: {candidate['finishReason']}"
            )
        text = "".join(
            part.get("text", "")
            for part in (candidate.get("content") or {}).get("parts") or []
            if not part.get("thought")
        )
        try:
            return _json(text)
        except ValueError:
            raise GymError("UPSTREAM_FAILED", "The drafting model returned no JSON.") from None


def drafters():
    """One model per role, from settings. No project means no drafting: the page says so."""
    project = os.environ.get("RLGYM_VERTEX_PROJECT_ID") or os.environ.get("VERTEX_PROJECT_ID")
    if not project:
        raise GymError(
            "CONFLICT",
            "No Vertex project is set for the RL Gym (RLGYM_VERTEX_PROJECT_ID), so the models cannot draft.",
        )
    location = (
        os.environ.get("RLGYM_VERTEX_LOCATION") or os.environ.get("VERTEX_LOCATION") or "global"
    )
    return {
        role: VertexGemini(
            os.environ.get(f"RLGYM_CUSTOM_CODE_{role.upper()}_MODEL", DEFAULT_MODELS[role]),
            project,
            location,
        )
        for role in ROLES
    }


def card_prompt(need):
    system = (
        "You write the plain-language card for a custom Python evaluator in a benchmark that grades AI agents on "
        "procedures. The card is what a person approves before any code exists. "
        + RULES
        + " Answer with JSON "
        'only: {"name", "checks", "passes_when", "fails_when", "inputs": [{"key", "source", '
        '"meaning"}], "output"}. source is one of case_reference, agent_output, case_records, setup. Keep the '
        "inputs to what the check needs; describe each input's JSON shape in its meaning."
    )
    user = json.dumps(
        {
            "need": "The step's result has no standard evaluator; write the card for checking the result itself.",
            "result_kind": need["result_kind"],
            "step_name": need["step"],
            "checked_elsewhere": need.get("parts", []),
            "fields_the_step_reads": need.get("reads", []),
            "result_shape_of_every_evaluator": RESULT_SHAPE,
        },
        indent=1,
    )
    return system, user


def code_prompt(card):
    allowed = ", ".join(sorted(custom_code.ALLOWED_IMPORTS))
    system = (
        "You write one Python 3.12 evaluator from an approved card. "
        + RULES
        + " Define exactly one top-level "
        "function evaluate(inputs). inputs is a read-only mapping holding the card's input keys; nested values are "
        'read-only mappings and tuples. Read inputs only as inputs["key"] or inputs.get("key"). Standard '
        f"library only, from: {allowed}. No files, network, eval, exec, globals or dunder attributes. "
        + RESULT_SHAPE
        + ' Answer with JSON only: {"code": "<the Python source>"}.'
    )
    return system, json.dumps({"card": card}, indent=1)


def explain_prompt(card, code):
    system = (
        "You review a Python evaluator against its card. Explain what the code does, step by step, in plain "
        "language a non-programmer can follow. For each step say whether it does what the card says. Flag any step "
        "that differs from the card, however small (for example 'above' where the card says 'at or above'). Answer "
        'with JSON only: {"steps": [{"text": "...", "matches_card": true|false, "difference": null|"..."}]}.'
    )
    return system, json.dumps({"card": card, "code": code}, indent=1)


def examples_prompt(card):
    system = (
        "You write judged examples and planted faults for an evaluator, from its card only; you never see its "
        "code. "
        + RULES
        + ' Each item is {"name", "inputs", "expected_pass", "why"}; inputs uses only the '
        "card's input keys, with made-up generic values. Examples: at least 6, both passing and failing, including "
        "the boundaries the card states. Planted faults: at least 4 wrong agent answers a careless evaluator could "
        "let through (for example an empty answer, a missing field, a near miss, the right shape with wrong "
        'content); each must have expected_pass false. Answer with JSON only: {"examples": [...], "faults": '
        "[...]}."
    )
    return system, json.dumps({"card": card}, indent=1)


def draft_card(model, need):
    card = model.complete(*card_prompt(need))
    problems = custom_code.card_problems(card)
    if problems:
        raise GymError(
            "UPSTREAM_FAILED", "The drafted card is incomplete: " + "; ".join(problems[:3])
        )
    return card


def draft_code(model, card):
    out = model.complete(*code_prompt(card))
    if not isinstance(out, dict) or not isinstance(out.get("code"), str) or not out["code"].strip():
        raise GymError("UPSTREAM_FAILED", "The code model returned no code.")
    return out["code"].rstrip() + "\n"


def explain(model, card, code):
    out = model.complete(*explain_prompt(card, code))
    steps = out.get("steps") if isinstance(out, dict) else None
    if not isinstance(steps, list) or not steps:
        raise GymError("UPSTREAM_FAILED", "The explaining model returned no steps.")
    return [
        {
            "text": str(step.get("text", "")),
            "matches_card": step.get("matches_card") is True,
            "difference": step.get("difference") or None,
        }
        for step in steps
        if isinstance(step, dict)
    ]


def draft_examples(model, card):
    out = model.complete(*examples_prompt(card))
    examples = out.get("examples") if isinstance(out, dict) else None
    faults = out.get("faults") if isinstance(out, dict) else None
    if not isinstance(examples, list) or not isinstance(faults, list):
        raise GymError("UPSTREAM_FAILED", "The examples model returned no examples.")
    problems = custom_code.vector_problems(examples, card) + custom_code.vector_problems(
        faults, card, faults=True
    )
    if problems or len(examples) < 4 or len(faults) < 3:
        raise GymError(
            "UPSTREAM_FAILED",
            "The drafted examples are unusable: " + "; ".join(problems[:3] or ["too few"]),
        )
    return examples, faults
