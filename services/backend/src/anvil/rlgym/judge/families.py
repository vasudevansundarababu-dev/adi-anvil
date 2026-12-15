"""Maker families and the judge family rule (principle 10 exception, owner 14 Dec 2026).

No model judges its own family. A Claude (Anthropic) run is judged by the Gemini (Google) judge, a Gemini run by the
Claude judge, and any third family by the Claude judge. A run with no eligible judge is refused with the reason.
The same mapping is in SQL (`systems.maker_family`, migration 110), so every registry row carries its family.
"""

import re

from anvil.rlgym.common import GymError

ANTHROPIC, GOOGLE = "anthropic", "google"
JUDGE_FAMILIES = (ANTHROPIC, GOOGLE)
LABEL = {ANTHROPIC: "Claude", GOOGLE: "Gemini"}
_ORGS = {"meta-llama": "meta", "google": "google", "mistralai": "mistral", "qwen": "alibaba", "deepseek-ai": "deepseek"}


def maker_family(provider, model_id):
    """The maker of a model, from its id first (a Claude model on Vertex is still Anthropic's)."""
    raw = (model_id or "").strip()
    org = raw.split("/", 1)[0].lower() if "/" in raw else ""
    m = raw.rsplit("/", 1)[-1].lower()
    if m.startswith("claude"):
        return ANTHROPIC
    if m.startswith(("gemini", "gemma")):
        return GOOGLE
    if m.startswith("gpt") or re.match(r"^o[0-9]", m):
        return "openai"
    if m.startswith(("mistral", "mixtral", "codestral", "magistral")):
        return "mistral"
    if m.startswith("llama") or org == "meta-llama":
        return "meta"
    if org:
        return _ORGS.get(org, org)
    provider = (provider or "").lower()
    if provider == ANTHROPIC:
        return ANTHROPIC
    if provider in ("google", "vertex"):
        return GOOGLE
    return provider or "unknown"


def judge_family_for(agent_family):
    """Which judge family scores a run of `agent_family`."""
    if agent_family == ANTHROPIC:
        return GOOGLE
    return ANTHROPIC


def choose_judge(agent_family, configured):
    """The judge for a run, or a refusal with the reason. `configured` maps family -> judge settings."""
    wanted = judge_family_for(agent_family)
    if wanted == agent_family:
        raise GymError("CONFLICT", "No model may judge its own family.")
    judge = (configured or {}).get(wanted)
    if not judge or not judge.get("model"):
        who = LABEL.get(agent_family, agent_family)
        raise GymError(
            "CONFLICT",
            f"No eligible judge for a {who} run: the {LABEL[wanted]} judge is not configured. "
            "No model judges its own family, so this run cannot be scored for wording.",
            {"agent_family": agent_family, "judge_family": wanted},
        )
    return wanted, judge


def writer_family_for(judge_family):
    """The calibration writer is always from a different family than the judge it tests."""
    return GOOGLE if judge_family == ANTHROPIC else ANTHROPIC


def suite_judges(agent_families, configured):
    """For a suite: which judge scores each agent family. In a mixed suite each family judges the other's runs."""
    return {family: choose_judge(family, configured)[0] for family in sorted(set(agent_families))}
