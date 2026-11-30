"""D-194 C (owner, 29 Nov 2026: "Ok implement C on telling what is missing, I accept ur argument that it is not spoon
feeding"): after an unreadable reply, the one retry says exactly what is wrong with the reply's FORMAT, never anything
about its content, and the messages are the same for every model.

Known cases: no "final" or "tool" key (its top-level keys listed); invalid JSON (where it failed); several JSON
objects; text around the object; not an object; empty; an unknown operation id. A reply still wrong after the message
stays a failure (no final answer). Recorded in the transcript as before. New runs only.
"""

import json
from types import SimpleNamespace

import pytest

from anvil.rlgym.live import agent

ANSWER = {
    "recommendation": "request_information",
    "rationale": "secret reasoning",
    "reason": "x",
}  # e0106-like
OPS = ["application.read", "documents.list", "recommend"]
HOW = '{"final": {...}} with the output fields'


@pytest.mark.parametrize(
    "reply,says",
    [
        (
            json.dumps(ANSWER),
            'Your reply has no "final" or "tool" key. Its top-level keys are: "recommendation", "rationale", "reason".',
        ),
        ("{}", 'Your reply has no "final" or "tool" key. Its top-level keys are: none.'),
        ("", "Your reply was empty."),
        ("   ", "Your reply was empty."),
        ('{"tool": "a"} {"tool": "b"}', "Your reply has 2 JSON objects."),
        (
            'First {"tool": "a"} then {"final": {}}',
            "Your reply has 2 JSON objects and text around them.",
        ),
        (
            'Here it is: {"recommendation": "x"}',
            'Your reply has text around its JSON object, and the object has no "final" or "tool" key '
            '(its top-level keys: "recommendation").',
        ),
        ('{"final": {"a": 1', "Your reply is not valid JSON: Expecting"),
        ('{\n  "final": {\n    "a": 1,\n  }\n}', "(line 4)"),
        (
            "I think the answer is to approve.",
            "Your reply is not valid JSON: Expecting value at character 0 (line 1).",
        ),
        ("[1, 2]", "Your reply is a JSON array, not an object."),
        ('"done"', "Your reply is a JSON string, not an object."),
        ("42", "Your reply is a JSON number, not an object."),
        ("null", "Your reply is JSON null, not an object."),
    ],
)
def test_the_retry_names_the_format_error(reply, says):
    msg = agent.format_nudge(reply)
    assert says in msg, msg
    assert HOW in msg and '{"tool": "<operation>"' in msg


def test_an_unknown_operation_is_named_as_unknown():
    msg = agent.format_nudge(
        '{"tool": "risk.compute", "args": {}}', OPS, unknown_tool="risk.compute"
    )
    assert msg.startswith('The operation "risk.compute" is unknown.')
    assert '"application.read", "documents.list", "recommend"' in msg


def test_it_says_nothing_about_the_content():
    """The keys are format (the owner's decision); the values, and whether the answer is right, are never said."""
    msg = agent.format_nudge(json.dumps(ANSWER))
    for word in (
        "request_information",
        "secret reasoning",
        "correct",
        "wrong",
        "missing",
        "should",
    ):
        assert word not in msg


def _run(replies, ops=None):
    it = iter(replies)
    log = {}
    policy = agent.live_agent(
        lambda m: SimpleNamespace(text=next(it), finish_reason="end_turn"),
        "Review.",
        ops or [],
        log=log,
        max_tool_calls=10,
    )
    return policy, log


def test_the_same_reply_gets_the_same_message_whatever_the_model():
    reply = json.dumps(ANSWER)
    msgs = set()
    for _model in ("gpt-oss", "claude-haiku", "claude-opus", "gemini"):
        policy, log = _run([reply, reply])
        assert next(policy) == {"final": None}
        msgs.add(log["turns"][0]["nudge"])
        assert log["nudge_version"] == agent.NUDGE_VERSION
    assert msgs == {agent.format_nudge(reply)}


def test_one_retry_and_a_reply_still_wrong_after_it_stays_a_failure():
    policy, log = _run(["not json", json.dumps(ANSWER)])
    assert next(policy) == {"final": None}  # no final answer: a failure, as before
    t1, t2 = log["turns"]
    assert t1["parsed"] == "unreadable" and t1["nudge"] == agent.format_nudge("not json")
    assert t2["parsed"] == "unreadable" and "nudge" not in t2  # one retry only
    assert log["unreadable_final"]["turns"] == [1, 2]


def test_a_reply_fixed_after_the_retry_is_read():
    seen = []

    def call(messages):
        seen.append([dict(m) for m in messages])
        return SimpleNamespace(
            text="not json" if len(seen) == 1 else '{"final": {}}', finish_reason="end_turn"
        )

    policy = agent.live_agent(call, "Review.", [], log={}, max_tool_calls=10)
    assert next(policy) == {"final": {}}
    assert seen[1][-1] == {"role": "user", "content": agent.format_nudge("not json")}


def test_an_unknown_operation_is_not_sent_and_gets_one_retry():
    policy, log = _run(
        ['{"tool": "risk.compute", "args": {}}', '{"tool": "application.read", "args": {}}'], OPS
    )
    first = next(policy)  # the unknown one was never yielded to the environment
    assert first == {"tool": "application.read", "args": {}}
    t1 = log["turns"][0]
    assert t1["parsed"] == "unreadable" and t1["nudge"].startswith(
        'The operation "risk.compute" is unknown.'
    )


def test_an_unknown_operation_twice_is_a_failure():
    bad = '{"tool": "risk.compute", "args": {}}'
    policy, log = _run([bad, bad], OPS)
    assert next(policy) == {"final": None}
    assert log["unreadable_final"]["error"] == 'unknown operation "risk.compute"'


def test_without_known_operations_a_tool_call_goes_through_as_before():
    policy, _ = _run(['{"tool": "anything", "args": {}}'])
    assert next(policy) == {"tool": "anything", "args": {}}
