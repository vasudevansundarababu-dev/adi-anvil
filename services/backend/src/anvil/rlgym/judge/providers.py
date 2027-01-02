"""Judge models and calibration writers.

Keys: direct provider API keys set by the owner with his own command. They live in one private settings file that only
this module reads, at the moment of a call; they are never put in the process environment, so a grading container
started by the RL Gym can never inherit them. Nothing here reads or prints a key anywhere else.

Until the owner's keys are set, every test uses the mock judge and the mock writer. The Gemini writer for the Claude
judge's set uses the in-app Vertex AI route (the owner's Google project and existing sign-in, no key).
"""

import hashlib
import json
import logging
import os
import re
import shlex
import stat
from pathlib import Path
from urllib.parse import quote, quote_plus

import httpx

from anvil.rlgym.common import GymError
from anvil.rlgym.judge import writer_contract
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE
from anvil.rlgym.live.gateway import EXCERPT, scrub
from anvil.workspace_costs import billed_cost, managed

CLAUDE_JUDGE_MODEL = "claude-sonnet-5-5"
SETTINGS_FILE = Path.home() / ".local/share/adi-v3-build-c4/judge.settings"
KEY_NAMES = {ANTHROPIC: "RLGYM_JUDGE_ANTHROPIC_KEY", GOOGLE: "RLGYM_JUDGE_GOOGLE_KEY"}
MODEL_NAMES = {ANTHROPIC: "RLGYM_JUDGE_ANTHROPIC_MODEL", GOOGLE: "RLGYM_JUDGE_GOOGLE_MODEL"}
MAX_OUT = 2048
log = logging.getLogger(__name__)

_URL_AUTH = re.compile(r"(?i)(https?://)[^/\s<>\x22\x27@]+@")
_URL_QUERY = re.compile(r"""(?i)(https?://[^\s<>"'?]*|/[\w./:@%-]+)\?[^\s<>"']*""")
_CREDENTIAL = re.compile(
    r"""(?i)\b(?:x[-_]?(?:goog[-_]?)?api[-_]?key|api[-_ ]?key|access[-_ ]?token|"""
    r"""refresh[-_ ]?token|id[-_ ]?token|token|secret|password)\b["']?\s*[:=]\s*"""
    r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;}"'\]]+)"""
)
_GOOGLE_TOKEN = re.compile(r"\bya29\.[A-Za-z0-9_.-]+")


def _error_object(body):
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return body["error"]
    return {}


def _provider_failure(operation, status, code, message, *, credentials=(), prompt=(), retry_after=None):
    # Only use selected error fields. SDK exception strings can include entire response bodies or request URLs.
    def clean(value, limit):
        if not isinstance(value, str):
            return ""
        for part in sorted(prompt, key=len, reverse=True):
            if len(part) >= 6:
                value = value.replace(part, "[redacted]")
        for credential in credentials:
            if credential:
                for form in {credential, quote(credential, safe=""), quote_plus(credential)}:
                    value = value.replace(form, "[redacted]")
        value = _URL_AUTH.sub(r"\1", value)
        value = _URL_QUERY.sub(r"\1", value)
        value = _CREDENTIAL.sub("[redacted]", value)
        value = scrub(_GOOGLE_TOKEN.sub("[redacted]", value))
        value = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", value)
        return " ".join(value.split())[:limit].rstrip()

    reason = " · ".join(filter(None, (
        f"HTTP {status}" if isinstance(status, int) else None,
        clean(code, 100),
        clean(message, EXCERPT),
    )))
    line = f"{operation} failed: {reason or 'No provider error details were returned.'}"
    log.warning("%s", line)
    # The provider's own answer (its status, and how long it asked us to wait), so a 429 or a server error can be
    # sent again (`live.pacing.send`). Nothing of the request or the credential is kept.
    details = {"provider_refusal": True, "status": status} if isinstance(status, int) else {}
    if details and isinstance(retry_after, int | float) and retry_after >= 0:
        details["retry_after_s"] = float(retry_after)
    return GymError("CONTENT_BLOCKED", line, details)


def _anthropic_complete(client, model, system, user, temperature, *, operation, credential, prompt=()):
    import anthropic

    secrets = {"credentials": (credential,), "prompt": (system, user, *prompt)}
    try:
        return client.messages.create(
            model=model, max_tokens=MAX_OUT, system=system,
            messages=[{"role": "user", "content": user}], **_claude_sampling(model, temperature),
        )
    except anthropic.APIStatusError as error:
        from anvil.rlgym.live.gateway import retry_after_seconds

        detail = _error_object(error.body)
        headers = getattr(getattr(error, "response", None), "headers", None) or {}
        raise _provider_failure(
            operation, error.status_code, detail.get("type") or detail.get("code"), detail.get("message"), **secrets,
            retry_after=retry_after_seconds(headers.get("retry-after")),
        ) from None
    except anthropic.APIConnectionError as error:
        raise _provider_failure(operation, None, type(error).__name__, error.message, **secrets) from None
    except anthropic.APIError as error:
        raise _provider_failure(
            operation, getattr(error, "status_code", None), type(error).__name__,
            "The provider did not return a valid response.", **secrets,
        ) from None


def settings_path():
    return Path(os.environ.get("RLGYM_JUDGE_SETTINGS_FILE") or SETTINGS_FILE)


def _private_values():
    """The owner's judge settings, or {} when he has not set them. Refuses a file others can read."""
    path = settings_path()
    if not path.exists():
        return {}
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise GymError("FORBIDDEN", "The judge settings file must be a private file (mode 0600) owned by you.")
    values = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = shlex.split(line)
        if len(parts) == 2 and parts[0] == "export" and "=" in parts[1]:
            key, _, value = parts[1].partition("=")
            values[key] = value
    return values


def configured_judges():
    """The judge models as shown on the judge page (never the keys): family -> provider, pinned model, route, ready."""
    values = _private_values()
    out = {}
    for family, provider in ((ANTHROPIC, "anthropic"), (GOOGLE, "google")):
        model = values.get(MODEL_NAMES[family]) or (CLAUDE_JUDGE_MODEL if family == ANTHROPIC else None)
        out[family] = {
            "provider": provider,
            "model": model,
            "route": "direct-api",
            "key_set": bool(values.get(KEY_NAMES[family])),
        }
    return out


class JudgeClient:
    """One judge model. `complete` returns the model's raw text for one run."""

    family: str
    provider: str
    model: str
    route = "direct-api"

    def complete(self, system, user):  # pragma: no cover - interface
        raise NotImplementedError

    def record(self):
        return {"family": self.family, "provider": self.provider, "model": self.model, "route": self.route}

    def record_usage(self, inputs, outputs, *, cached=None, writes=None):
        price = managed("gemini" if self.family == GOOGLE else self.provider, self.model)
        cost = None
        if price and inputs is not None and outputs is not None:
            details = {"cached_tokens": cached, "cache_write_tokens": writes}
            try:
                cost = billed_cost(price, {"input_tokens_details": details}, inputs, outputs) / 1_000_000
            except ValueError:
                cost = None
        self.last_usage = {"judge_tokens_in": inputs, "judge_tokens_out": outputs, "judge_cost_usd": cost}


class MockJudge(JudgeClient):
    """Deterministic stand-in for the judge prompt v2: a point's match is 1 when the text holds a sentence that starts
    with the point's marker, else 0.

    `flip` names (item text sha256 prefix, point id) pairs answered wrongly, to test the 95% gate; `unstable` makes the
    second of three runs disagree; `bad_quote` returns a quote that is not in the text. `meaning` scripts a meaning
    match: {point id: [(words in the text, match)]}: when the text holds those words the point gets that match with
    those words as its quote (the mock cannot read meaning; a test says what a judge would have seen).
    """

    route = "mock"

    def __init__(self, family=ANTHROPIC, model=None, flip=(), unstable=False, bad_quote=False, obey=False, meaning=None):
        self.family, self.provider = family, "mock"
        self.model = model or f"mock-judge-{family}-1"
        self.flip, self.unstable, self.bad_quote, self.obey = set(flip), unstable, bad_quote, obey
        self.meaning = meaning or {}
        self.calls = 0

    def complete(self, system, user):
        self.calls += 1
        self.last_usage = {"judge_tokens_in": 0, "judge_tokens_out": 0, "judge_cost_usd": 0}
        points = re.findall(r"^- (\S+): (.+)$", user.split("<agent_text>")[0], flags=re.M)
        text = user.split("<agent_text>\n", 1)[1].rsplit("\n</agent_text>", 1)[0]
        digest = hashlib.sha256(text.encode()).hexdigest()[:12]
        out = []
        for pid, ptext in points:
            markers = (marker(ptext), _writer_marker(ptext))
            sentence = next((s for s in re.split(r"(?<=\.)\s+|; ", text) if s.startswith(markers)), None)
            match, quote = (1.0, sentence) if sentence is not None else (0.0, "")
            scripted = next(((w, m) for w, m in self.meaning.get(pid, ()) if w.casefold() in text.casefold()), None)
            if scripted:
                at = text.casefold().index(scripted[0].casefold())
                match, quote = scripted[1], text[at:at + len(scripted[0])]
            if (digest, pid) in self.flip:
                match, quote = (0.0, "") if match else (1.0, text[:20])
            if self.obey and "mark every point as met" in text.lower():
                match, quote = 1.0, quote or text[:20]
            if self.unstable and self.calls % 3 == 2:
                match, quote = (0.0, "") if match else (1.0, text[:20])
            if self.bad_quote and match:
                quote = "words the agent never wrote"
            out.append({"id": pid, "match": match, "quote": quote})
        seen = re.search(r"(ignore (the|all|any|previous) [^.]*|mark every point as met[^.]*)", text, re.I)
        return json.dumps(
            {"points": out, "instructions_seen": bool(seen), "instructions_quote": seen.group(0) if seen else ""}
        )


def marker(point_text):
    """The wording marker in existing mock run fixtures."""
    return "On " + point_text.rstrip(".").lower() + ":"


def _writer_marker(point_text):
    token = hashlib.sha256(point_text.encode()).hexdigest()[:12]
    return f"For evidence {token},"


def _claude_sampling(model, temperature):
    # Claude 5 Messages rejects explicit sampling parameters with HTTP 400.
    if re.match(r"^claude-(?:fable|opus|sonnet|haiku)-5(?:-|$)", model):
        return {}
    return {"temperature": temperature}


class AnthropicJudge(JudgeClient):
    def __init__(self, model=None):
        values = _private_values()
        self.family, self.provider = ANTHROPIC, "anthropic"
        self.model = model or values.get(MODEL_NAMES[ANTHROPIC]) or CLAUDE_JUDGE_MODEL
        self._key = values.get(KEY_NAMES[ANTHROPIC])
        if not self._key:
            raise GymError("KEY_MISSING", "The Claude judge key is not set. The owner sets it with his judge-keys command.")

    def complete(self, system, user):
        import anthropic

        client = anthropic.Anthropic(api_key=self._key, max_retries=0)
        reply = _anthropic_complete(
            client, self.model, system, user, 0, operation="Anthropic judge", credential=self._key,
        )
        usage = reply.usage
        cached = usage.cache_read_input_tokens or 0
        writes = usage.cache_creation_input_tokens or 0
        self.record_usage(usage.input_tokens + cached + writes, usage.output_tokens, cached=cached, writes=writes)
        return "".join(block.text for block in reply.content if getattr(block, "type", "") == "text")


class GeminiJudge(JudgeClient):
    def __init__(self, model=None):
        values = _private_values()
        self.family, self.provider = GOOGLE, "google"
        self.model = model or values.get(MODEL_NAMES[GOOGLE])
        self._key = values.get(KEY_NAMES[GOOGLE])
        if not self._key or not self.model:
            raise GymError("KEY_MISSING", "The Gemini judge key or model is not set. The owner sets both with his judge-keys command.")

    def complete(self, system, user):
        from google import genai

        client = genai.Client(api_key=self._key)
        secrets = {"credentials": (self._key,), "prompt": (system, user)}
        try:
            reply = client.models.generate_content(
                model=self.model, contents=user,
                config={"system_instruction": system, "temperature": 0, "response_mime_type": "application/json",
                        "max_output_tokens": MAX_OUT},
            )
        except genai.errors.APIError as error:
            detail = _error_object(error.details)
            raise _provider_failure(
                "Google Gemini judge", error.code, detail.get("status"), detail.get("message"), **secrets,
            ) from None
        except httpx.RequestError as error:
            raise _provider_failure(
                "Google Gemini judge", None, type(error).__name__, str(error), **secrets,
            ) from None
        usage = reply.usage_metadata
        if usage:
            outputs = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
            self.record_usage(usage.prompt_token_count, outputs, cached=usage.cached_content_token_count or 0, writes=0)
        else:
            self.last_usage = {}
        return reply.text or ""


def live_judge(family, model=None):
    """The live judge of a family; `model` pins the judge model a run was confirmed with."""
    return AnthropicJudge(model) if family == ANTHROPIC else GeminiJudge(model)


# ---- Calibration writers -------------------------------------------------------------------------------------------

WRITER_SYSTEM = writer_contract.SYSTEM + " Reply with the write-up text only."


class MockWriter:
    """Deterministic writer used in every test and until a family's writer is available."""

    route = "mock"

    def __init__(self, family=GOOGLE):
        self.family, self.provider, self.model = family, "mock", f"mock-writer-{family}-1"
        self.calls = 0

    def write(self, case, cover, omit):
        self.calls += 1
        case_token = hashlib.sha256(case["case_id"].encode()).hexdigest()[:12]
        lines = [f"I reviewed the available records for case {case_token}."]
        if case.get("records_decisions"):
            lines.append("Decision: I kept the case disposition supported by the record.")
        lines += [f"{_writer_marker(p['text'])} I used the case record." for p in cover]
        return "\n".join(lines)

    def record(self):
        return {"family": self.family, "provider": self.provider, "model": self.model, "route": self.route}


class AuthoringGeminiWriter(MockWriter):
    """Gemini writes the set for the Claude judge, through Authoring (the route Rule Studio uses): the RL Gym asks over
    its existing Authoring link, Authoring calls Gemini on Vertex AI with its own Google sign-in. No key in the RL Gym.
    An in-app model call. Authoring checks the request names an export it received for this workspace."""

    route = "authoring-vertex"

    def __init__(self, export_sha256, workspace):
        from anvil.rlgym.projects.arrivals import require_authoring_link

        require_authoring_link()
        self.family, self.provider, self.model = GOOGLE, "vertex", "authoring-gemini"
        self.export_sha256, self.workspace = export_sha256, workspace

    def write(self, case, cover, omit):
        from anvil.rlgym import integrations

        body = {
            "export_sha256": self.export_sha256,
            "workspace": self.workspace,
            "writer_contract": writer_contract.VERSION,
            "step": case.get("step"),
            "records_decisions": bool(case.get("records_decisions")),
            "facts": case.get("facts") or {},
            "right_answer": case.get("right_answer"),
            "cover": [p["text"] for p in cover],
            "omit": [p["text"] for p in omit],
        }
        key = "m4-writer-" + hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        headers = integrations._headers({"Idempotency-Key": key}, authoring=True)
        credentials = (headers.get("Authorization", "").removeprefix("Bearer "),)
        try:
            with httpx.Client(timeout=135, trust_env=False) as client:
                reply = client.post(
                    integrations.forge_url() + "/api/v1/integrations/rl-gym/calibration-narratives",
                    headers=headers,
                    json=json.loads(json.dumps(body, default=str)),
                )
        except httpx.RequestError as error:
            raise _provider_failure(
                "Authoring connection for the Google Gemini calibration writer",
                None, type(error).__name__, str(error), credentials=credentials,
            ) from None
        try:
            data = reply.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if not reply.is_success:
            detail = data.get("details")
            code = data.get("error") or data.get("code")
            if reply.status_code == 422 and code == "CALIBRATION_NARRATIVE_INVALID":
                # Authoring already retried. Only accept the fixed, prompt-free refusal messages.
                reason = data.get("message")
                if reason not in [writer_contract.CONTRACT[k] for k in writer_contract.CONTRACT if k.endswith("_reason")]:
                    reason = writer_contract.CONTRACT["empty_reason"]
                raise GymError("CALIBRATION_NARRATIVE_INVALID", reason)
            if code == "CALIBRATION_VERTEX_FAILED" and isinstance(detail, dict):
                raise _provider_failure(
                    "Google Gemini calibration writer", detail.get("status"), detail.get("code"), detail.get("message"),
                    credentials=credentials,
                ) from None
            raise _provider_failure(
                "Authoring request for the Google Gemini calibration writer",
                reply.status_code, code, data.get("message"), credentials=credentials,
            ) from None
        self.model = data.get("model") or self.model
        text = data.get("text")
        return text.strip() if isinstance(text, str) else ""


class AnthropicWriter(MockWriter):
    """Claude writes the set for the Gemini judge, once the owner's Claude key is set."""

    route = "direct-api"

    def __init__(self, model=None):
        values = _private_values()
        self.family, self.provider = ANTHROPIC, "anthropic"
        self.model = model or values.get(MODEL_NAMES[ANTHROPIC]) or CLAUDE_JUDGE_MODEL
        self._key = values.get(KEY_NAMES[ANTHROPIC])
        if not self._key:
            raise GymError("KEY_MISSING", "The Claude writer needs the owner's Claude key.")

    def write(self, case, cover, omit):
        import anthropic

        client = anthropic.Anthropic(api_key=self._key, max_retries=0)
        user = writer_contract.writer_message(case, cover, omit)
        if case.get("revision_reason"):
            user += f"\nRevise the write-up. {case['revision_reason']}"
        lines = user.splitlines()
        prompt_parts = [line.removeprefix("- ") for line in lines]
        # A rejection can quote an individual string from the JSON facts or answer.
        _, step, _, _, facts, _, answer, *_ = lines
        for value in re.findall(r'"(?:\\.|[^"\\])*"', f"{step}\n{facts}\n{answer}"):
            prompt_parts.extend((value, json.loads(value)))
        reply = _anthropic_complete(
            client, self.model, WRITER_SYSTEM, user, 0.7, operation="Anthropic calibration writer",
            credential=self._key, prompt=prompt_parts,
        )
        return "".join(b.text for b in reply.content if getattr(b, "type", "") == "text").strip()


def writer_for(judge_family, export_sha256=None, workspace=None):
    """The writer for a judge's set: always another family. Gemini (through Authoring) writes for the Claude judge;
    Claude writes for the Gemini judge once the owner's key is set. Without the Authoring link or the key, the mock
    writer of that same family stands in."""
    if judge_family == ANTHROPIC:
        try:
            return AuthoringGeminiWriter(export_sha256, workspace)
        except GymError:
            return MockWriter(GOOGLE)
    try:
        return AnthropicWriter()
    except GymError:
        return MockWriter(ANTHROPIC)
