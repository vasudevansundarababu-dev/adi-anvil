"""Provider calls are sent again after a 429, an overload or a server error (owner, 2 Jan 2027: "add the retry with
parallel cases"): exponential backoff with jitter from about 2 s, Retry-After honoured, 3 retries, then the refusal is
the call's answer. No database (no pacing rate is given, and a server error waits for its own call only), no network.
Whole episodes and the judge gate are proven on a disposable database in tests/e017/test_parallel_suite_cases.py."""

import datetime as dt

import httpx
import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.judge import providers
from anvil.rlgym.live import gateway, pacing


def refusal(status, retry_after=None):
    details = {"status": status, **({"retry_after_s": retry_after} if retry_after is not None else {})}
    return GymError("LIVE_REFUSED", f"Provider answered {status}", details)


def flaky(*answers):
    calls = []

    def call():
        calls.append(1)
        answer = answers[len(calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return call, calls


def test_a_500_then_an_answer_sends_the_one_call_again():
    call, calls = flaky(refusal(500), "answer")
    slept, retries = [], []
    assert pacing.send("p", None, call, retries=retries, sleep=slept.append) == "answer"
    assert len(calls) == 2 and len(slept) == 1 and 1.5 <= slept[0] <= 2.5
    assert retries == [{"reason": "provider answered 500", "status": 500, "waited_s": slept[0], "retry_after": False,
                        "detail": f"no completion; this call waited {slept[0]} s, then was sent again",
                        "cost_usd": 0}]


def test_three_retries_then_the_refusal_is_the_answer_and_says_so():
    call, calls = flaky(*[refusal(503)] * 4)
    slept, retries = [], []
    with pytest.raises(GymError) as failed:
        pacing.send("p", None, call, retries=retries, sleep=slept.append)
    assert len(calls) == 4 and len(retries) == 3
    assert failed.value.message == "Provider answered 503 (after 3 retries)"
    # Exponential with jitter: about 2, 4, 8 s.
    for wait, base in zip(slept, (2, 4, 8), strict=True):
        assert base * 0.75 <= wait <= base * 1.25


def test_three_500s_then_an_answer_still_succeeds():
    call, calls = flaky(refusal(500), refusal(502), refusal(504), "answer")
    assert pacing.send("p", None, call, sleep=lambda _s: None) == "answer" and len(calls) == 4


def test_a_retry_after_is_honoured():
    call, _ = flaky(refusal(429, retry_after=7), "answer")
    slept, retries = [], []
    assert pacing.send("p", None, call, retries=retries, sleep=slept.append, shared_hold=False) == "answer"
    assert slept == [7.0] and retries[0]["retry_after"] is True and retries[0]["status"] == 429


def test_the_waits_of_one_call_never_pass_the_reservations_hold():
    call, calls = flaky(refusal(429, retry_after=120), refusal(429, retry_after=120), "answer")
    with pytest.raises(GymError):
        pacing.send("p", None, call, sleep=lambda _s: None, shared_hold=False)
    assert len(calls) == 2  # 120 + 120 s would pass MAX_WAIT_S: the second refusal is the answer
    assert pacing.backoff(0, asked=10_000) == pacing.MAX_WAIT_S


@pytest.mark.parametrize("status", [400, 401, 404, 422])
def test_other_refusals_are_not_sent_again(status):
    call, calls = flaky(refusal(status), "answer")
    with pytest.raises(GymError):
        pacing.send("p", None, call, sleep=lambda _s: None)
    assert len(calls) == 1


def test_an_ambiguous_dispatch_is_never_sent_again():
    call, calls = flaky(gateway.Ambiguous("Sent, no answer"), "answer")
    with pytest.raises(gateway.Ambiguous):
        pacing.send("p", None, call, sleep=lambda _s: None)
    assert len(calls) == 1


def test_jitter_stays_within_a_quarter_of_the_base():
    assert pacing.backoff(0, rand=lambda: 0.0) == 1.5 and pacing.backoff(0, rand=lambda: 1.0) == 2.5
    assert pacing.backoff(2, rand=lambda: 0.5) == 8


def test_retry_after_as_seconds_or_a_date():
    now = dt.datetime(2027, 1, 2, 12, 0, tzinfo=dt.UTC)
    assert gateway.retry_after_seconds("3") == 3.0
    assert gateway.retry_after_seconds("Sat, 02 Jan 2027 12:00:30 GMT", now=now) == 30.0
    assert gateway.retry_after_seconds("soon") is None and gateway.retry_after_seconds(None) is None
    answer = gateway.provider_answer(httpx.Response(429, headers={"retry-after": "4"}, text="slow down"))
    assert answer == {"status": 429, "excerpt": "slow down", "retry_after_s": 4.0}
    assert "retry_after_s" not in gateway.provider_answer(httpx.Response(500, text="x"))


def test_a_judge_provider_failure_carries_its_status_and_retry_after():
    import anthropic

    class Client:
        class messages:  # noqa: N801 - the SDK's shape
            @staticmethod
            def create(**_):
                request = httpx.Request("POST", "https://example.invalid/v1/messages")
                response = httpx.Response(529, headers={"retry-after": "2"}, request=request)
                raise anthropic.APIStatusError("overloaded", response=response,
                                               body={"error": {"type": "overloaded_error", "message": "busy"}})

    with pytest.raises(GymError) as failed:
        providers._anthropic_complete(Client(), "claude-judge", "system", "user text", 0, operation="Anthropic judge",
                                      credential="sk-not-a-key")
    assert failed.value.code == "CONTENT_BLOCKED"
    assert failed.value.details == {"provider_refusal": True, "status": 529, "retry_after_s": 2.0}
    assert pacing.refused_status(failed.value) == 529 and pacing.retry_after(failed.value) == 2.0
    # A failure with no status (a connection error) is not a provider refusal.
    assert pacing.refused_status(providers._provider_failure("x", None, "ConnectError", "down")) is None
