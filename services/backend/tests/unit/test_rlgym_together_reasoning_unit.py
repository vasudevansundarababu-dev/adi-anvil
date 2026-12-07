"""Together-served open-weight models (owner, 3 Dec 2026, via the coordinator: what running them needs goes into the
one build). The rest was already there: the endpoint (a fixed base URL per hosted provider), the model id, the key (a
named secret, never logged) and cost per token (the approval's verified prices, every call in the ledger).

What this adds is reasoning models (Together's docs, "Reasoning"). Most return their chain of thought in its own
field (`reasoning`, or `reasoning_content` for Kimi and GLM) beside the answer in `content`. DeepSeek-R1 and its
distillations write it into `content` inside <think>…</think>. The answer is what follows the thinking. A draft
action inside the thinking is never taken, and the thinking is logged with its turn and never sent back. Fake
transport and fake replies; no call."""

from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.live import agent as la
from anvil.rlgym.live import approvals
from anvil.rlgym.live import gateway as gw

ACTION = '{"tool": "evidence.read", "args": {"evidence_id": "EV-2"}}'
DRAFT = 'Maybe {"tool": "evidence.read", "args": {"evidence_id": "EV-1"}} first? No: EV-2 holds the transfer.'
MSGS = [{"role": "system", "content": "Protocol."}, {"role": "user", "content": "Task."}]


@pytest.mark.parametrize(
    "content, answer, thought",
    [
        (ACTION, ACTION, None),  # no thinking: the reply as it is
        (f"<think>\n{DRAFT}\n</think>\n\n{ACTION}", ACTION, DRAFT),  # DeepSeek-R1
        (
            f"{DRAFT}\n</think>\n\n{ACTION}",
            ACTION,
            DRAFT,
        ),  # the chat template opened the tag in the prompt
        (f"<think>\n{DRAFT}", "", DRAFT),  # out of tokens while thinking: no answer
        (f"Here it is. <think>{DRAFT}</think> {ACTION}", f"Here it is.  {ACTION}", DRAFT),
        (
            '{"final": {"note": "it wrote <think>"}}',
            '{"final": {"note": "it wrote <think>"}}',
            None,
        ),  # JSON as it stands
        ("", "", None),
    ],
)
def test_thinking_written_into_the_reply_is_split_from_the_answer(content, answer, thought):
    assert gw.split_thinking(content) == (answer, thought)


def gateway(message, usage=None):
    def handler(r):
        return httpx.Response(
            200,
            json={
                "id": "c1",
                "model": "deepseek-ai/DeepSeek-R1",
                "choices": [{"message": message, "finish_reason": "stop"}],
                "usage": usage or {"prompt_tokens": 1200, "completion_tokens": 900},
            },
        )

    return gw.Gateway(
        transport=httpx.MockTransport(handler),
        credentials={"together": SecretStr("key-for-together")},
    )


@pytest.mark.parametrize(
    "message, source",
    [
        (
            {"role": "assistant", "content": f"<think>{DRAFT}</think>\n{ACTION}"},
            "<think> in the reply",
        ),  # DeepSeek-R1
        (
            {"role": "assistant", "content": ACTION, "reasoning": DRAFT},
            "reasoning field",
        ),  # DeepSeek V4 Pro, GPT-OSS
        (
            {"role": "assistant", "content": ACTION, "reasoning_content": DRAFT},
            "reasoning field",
        ),  # Kimi K3, GLM-5.2
    ],
)
def test_a_together_reasoning_model_answers_in_its_content_and_its_thinking_is_kept_apart(
    message, source
):
    out = gateway(message).complete(
        "together", "deepseek-ai/DeepSeek-R1", MSGS, max_output_tokens=8000
    )
    assert (out.text, out.reasoning, out.reasoning_source) == (ACTION, DRAFT, source)
    # Billed as the provider counted it (the thinking is output), at the approval's verified prices per MTok.
    assert (out.tokens_in, out.tokens_out) == (1200, 900)
    prices = {"price_in_per_mtok_usd": "3", "price_out_per_mtok_usd": "7"}
    assert approvals.call_cost(prices, out) == Decimal("0.0099")


def test_a_model_without_reasoning_is_read_as_before():
    out = gateway({"role": "assistant", "content": ACTION}).complete(
        "together", "meta-llama/Llama-3.3-70B", MSGS
    )
    assert (out.text, out.reasoning, out.reasoning_source) == (ACTION, None, None)


def test_a_draft_action_in_the_thinking_is_never_taken():
    reply = f"<think>{DRAFT}</think>\n{ACTION}"
    g = gateway({"role": "assistant", "content": reply})
    policy = la.live_agent(
        lambda m: g.complete("together", "deepseek-ai/DeepSeek-R1", m),
        "Review case C-4.",
        [{"operation_id": "evidence.read"}],
        max_tool_calls=10,
    )
    assert next(policy) == {"tool": "evidence.read", "args": {"evidence_id": "EV-2"}}
    # Read whole, the reply's first JSON object is the draft's.
    assert gw.parse_json(reply)["args"] == {"evidence_id": "EV-1"}


class Reply:
    def __init__(self, text, reasoning=None):
        self.text, self.reasoning = text, reasoning
        self.reasoning_source = "reasoning field" if reasoning else None
        self.tokens_in, self.tokens_out = 10, 5
        self.finish_reason, self.request_id = "stop", "req-1"


def test_the_thinking_is_logged_with_its_turn_and_never_sent_back():
    replies = iter([Reply(ACTION, DRAFT), Reply('{"final": {"decision": "monitor"}}')])
    sent = []

    def call(messages):
        sent.append([dict(m) for m in messages])
        return next(replies)

    log = {}
    policy = la.live_agent(
        call, "Review case C-4.", [{"operation_id": "evidence.read"}], log=log, max_tool_calls=10
    )
    assert next(policy) == {"tool": "evidence.read", "args": {"evidence_id": "EV-2"}}
    assert policy.send({"records": []}) == {"final": {"decision": "monitor"}}
    t1, t2 = log["turns"]
    assert (t1["raw"], t1["reasoning"], t1["reasoning_source"]) == (
        ACTION,
        DRAFT,
        "reasoning field",
    )
    assert "reasoning" not in t2
    assert sent[1][2] == {"role": "assistant", "content": ACTION}
    assert all(DRAFT not in m["content"] for m in sent[1])
