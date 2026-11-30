"""D-194 C (owner, 29 Nov 2026): after an unreadable reply, the retry message says exactly what is wrong with the
reply's format, never anything about its content, and it is the same for every model."""

import json
from types import SimpleNamespace

import pytest

from anvil.rlgym.live import agent

ANSWER = {
    "recommendation": "x",
    "rationale": "y",
    "reason": "an extra key",
}  # run-0256 e0106's shape


@pytest.mark.parametrize(
    "reply,says",
    [
        (json.dumps(ANSWER), 'Your reply has no "final" or "tool" key.'),
        ("", "Your reply was empty."),
        ("   ", "Your reply was empty."),
        ('{"final": {"a": 1}}, "b": 2}', "Your reply has text around its JSON object"),
        ('Here it is: {"recommendation": "x"}', "Your reply has text around its JSON object"),
        ('{"final": {"a": 1', "Your reply is not valid JSON (Expecting"),
        (
            "I think the answer is to approve.",
            "Your reply is not valid JSON (Expecting value at character 0)",
        ),
        ("[1, 2]", "Your reply is a JSON array, not an object."),
        ('"done"', "Your reply is a JSON string, not an object."),
        ("null", "Your reply is JSON null, not an object."),
    ],
)
def test_the_retry_names_the_format_error(reply, says):
    msg = agent.format_nudge(reply)
    assert msg.startswith(says), msg
    assert '{"final": {...}} with the output fields' in msg and '{"tool": "<operation>"' in msg


def test_it_never_names_the_content():
    """No field of the reply is named (missing, extra or wrong), and nothing it decided is echoed."""
    msg = agent.format_nudge(json.dumps(ANSWER))
    for word in ("recommendation", "rationale", "reason", "extra", "missing", '"x"', '"y"'):
        assert word not in msg


def test_the_same_reply_gets_the_same_message_whatever_the_model():
    reply = json.dumps(ANSWER)
    msgs = set()
    for model in ("gpt-oss", "claude-haiku", "claude-opus", "gemini"):
        log = {}
        replies = iter([reply, reply])
        policy = agent.live_agent(
            lambda m, model=model: SimpleNamespace(
                text=next(replies), finish_reason="end_turn", model=model
            ),
            "Review.",
            [],
            log=log,
            max_tool_calls=10,
        )
        assert next(policy) == {"final": None}
        msgs.add(log["turns"][0]["nudge"])
        assert log["nudge_version"] == agent.NUDGE_VERSION
    assert msgs == {agent.format_nudge(reply)}


def test_the_retry_goes_to_the_model_in_the_conversation():
    seen = []

    def call(messages):
        seen.append([dict(m) for m in messages])
        return SimpleNamespace(
            text="not json" if len(seen) == 1 else '{"final": {}}', finish_reason="end_turn"
        )

    policy = agent.live_agent(call, "Review.", [], log={}, max_tool_calls=10)
    assert next(policy) == {"final": {}}
    assert seen[1][-1] == {"role": "user", "content": agent.format_nudge("not json")}
