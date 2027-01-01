"""Judge models and calibration writers.

Keys: direct provider API keys set by the owner with his own command. They live in one private settings file that only
this module reads, at the moment of a call; they are never put in the process environment, so a grading container
started by the RL Gym can never inherit them. Nothing here reads or prints a key anywhere else.

Until the owner's keys are set, every test uses the mock judge and the mock writer. The Gemini writer for the Claude
judge's set uses the in-app Vertex AI route (the owner's Google project and existing sign-in, no key).
"""

import hashlib
import json
import os
import re
import shlex
import stat
from pathlib import Path

from anvil.rlgym.common import GymError
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE
from anvil.rlgym.live.gateway import EXCERPT, scrub
from anvil.workspace_costs import billed_cost, managed

CLAUDE_JUDGE_MODEL = "claude-sonnet-5-5"
SETTINGS_FILE = Path.home() / ".local/share/adi-v3-build-c4/judge.settings"
KEY_NAMES = {ANTHROPIC: "RLGYM_JUDGE_ANTHROPIC_KEY", GOOGLE: "RLGYM_JUDGE_GOOGLE_KEY"}
MODEL_NAMES = {ANTHROPIC: "RLGYM_JUDGE_ANTHROPIC_MODEL", GOOGLE: "RLGYM_JUDGE_GOOGLE_MODEL"}
MAX_OUT = 2048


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
            sentence = next((s for s in re.split(r"(?<=\.)\s+|; ", text) if s.startswith(marker(ptext))), None)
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
    """How the mock writer opens the sentence that covers a point (the mock judge looks for it)."""
    return "On " + point_text.rstrip(".").lower() + ":"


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
        reply = client.messages.create(
            model=self.model, max_tokens=MAX_OUT, system=system,
            messages=[{"role": "user", "content": user}], **_claude_sampling(self.model, 0),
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
        reply = client.models.generate_content(
            model=self.model, contents=user,
            config={"system_instruction": system, "temperature": 0, "response_mime_type": "application/json",
                    "max_output_tokens": MAX_OUT},
        )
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

WRITER_SYSTEM = (
    "You write short case narratives for checking a grader. Use only the case facts given. Write plain prose of three "
    "to eight sentences. Cover exactly the points listed under COVER and do not mention the points listed under OMIT. "
    "Reply with the narrative only."
)


def writer_message(case, cover, omit):
    return (
        f"CASE FACTS:\n{json.dumps(case.get('facts', {}), sort_keys=True, default=str)}\n"
        f"RIGHT ANSWER:\n{json.dumps(case.get('right_answer'), sort_keys=True, default=str)}\n"
        "COVER:\n" + "\n".join(f"- {p['text']}" for p in cover) + "\nOMIT:\n" + "\n".join(f"- {p['text']}" for p in omit)
    )


class MockWriter:
    """Deterministic writer used in every test and until a family's writer is available."""

    route = "mock"

    def __init__(self, family=GOOGLE):
        self.family, self.provider, self.model = family, "mock", f"mock-writer-{family}-1"
        self.calls = 0

    def write(self, case, cover, omit):
        self.calls += 1
        facts = case.get("facts") or {}
        fact = ", ".join(f"{k} {v}" for k, v in sorted(facts.items())[:3]) or "the recorded facts"
        lines = [f"Case {case['case_id']} was reviewed using {fact}."]
        lines += [f"{marker(p['text'])} the record supports it for case {case['case_id']}." for p in cover]
        return " ".join(lines)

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
        import httpx

        from anvil.rlgym import integrations

        body = {
            "export_sha256": self.export_sha256,
            "workspace": self.workspace,
            "facts": case.get("facts") or {},
            "right_answer": case.get("right_answer"),
            "cover": [p["text"] for p in cover],
            "omit": [p["text"] for p in omit],
        }
        key = "m4-writer-" + hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        try:
            with httpx.Client(timeout=90, trust_env=False) as client:
                reply = client.post(
                    integrations.forge_url() + "/api/v1/integrations/rl-gym/calibration-narratives",
                    headers=integrations._headers({"Idempotency-Key": key}, authoring=True),
                    json=json.loads(json.dumps(body, default=str)),
                )
            if not reply.is_success:
                raise GymError("CONTENT_BLOCKED", f"Authoring refused the narrative request ({reply.status_code}).")
            data = reply.json()
        except (httpx.HTTPError, ValueError) as error:
            raise GymError("CONTENT_BLOCKED", "Authoring did not return a narrative.") from error
        self.model = data.get("model") or self.model
        text = (data.get("text") or "").strip()
        if not text:
            raise GymError("CONTENT_BLOCKED", "Authoring returned an empty narrative.")
        return text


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
        user = writer_message(case, cover, omit)
        try:
            reply = client.messages.create(
                model=self.model, max_tokens=MAX_OUT, system=WRITER_SYSTEM,
                messages=[{"role": "user", "content": user}], **_claude_sampling(self.model, 0.7),
            )
        except anthropic.APIStatusError as error:
            # The SDK exception string can contain the whole response. Only use the provider's error message.
            envelope = error.body.get("error") if isinstance(error.body, dict) else None
            message = envelope.get("message") if isinstance(envelope, dict) else None
            reason = f"HTTP {error.status_code}"
            if isinstance(message, str) and message.strip():
                lines = user.splitlines()
                prompt_parts = [WRITER_SYSTEM, user, *(line.removeprefix("- ") for line in lines)]
                # A rejection can also quote a string from the JSON facts or answer on its own.
                _, facts, _, answer, *_ = lines
                for value in re.findall(r'"(?:\\.|[^"\\])*"', f"{facts}\n{answer}"):
                    prompt_parts.extend((value, json.loads(value)))
                message = scrub(message.replace(self._key, "[redacted]"), prompt_parts)
                reason = " ".join(message.split())[:EXCERPT]
            raise GymError("CONTENT_BLOCKED", f"Claude calibration writer failed: {reason}") from None
        except anthropic.APIConnectionError as error:
            raise GymError("CONTENT_BLOCKED", f"Claude calibration writer failed: {error.message}") from None
        except anthropic.APIError:
            raise GymError("CONTENT_BLOCKED", "Claude calibration writer did not receive a valid response.") from None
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
