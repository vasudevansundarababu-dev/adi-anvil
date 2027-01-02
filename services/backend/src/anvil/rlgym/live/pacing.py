"""E-017: provider-level pacing and backoff, shared by every lane, scorer and process on one database.

Opus and Haiku share one Anthropic account, so lanes on the same provider can interfere: each paid request first
claims the next free slot of its provider (and of its own model), spaced at the requests per minute allowed. The slot
is a time in the database (runs.pacing_claim), so threads and processes agree. After a 429 (rate limited) or an
overload answer, the provider is held for a backoff, and the request is sent again: the provider refused it, so
nothing was processed or billed (ambiguous dispatch is never retried; that rule is unchanged).

Owner, 2 Jan 2027 ("add the retry with parallel cases"): a provider's server error (500, 502, 503, 504) is a definite
answer with no completion, so the same call is sent again too. Backoff is exponential with jitter, starting near 2 s,
and a Retry-After the provider gave is honoured; after RETRIES the refusal is the call's answer, as before. Only the
one call is sent again: the conversation and its tool calls are never replayed. A rate limit (429, 529) holds every
lane on the provider; a server error waits for this request only.

The provider's rpm is the workspace's Runner setting when stated; otherwise the calling model's own rpm, so a shared
account is paced at the strictest model using it; otherwise DEFAULT_RPM.
"""

import random
import time

DEFAULT_RPM = 30
MAX_WAIT_S = 180  # the most a request waits for its slot plus backoffs; reservations are held at least this long
RATE_STATUSES = (429, 529)  # rate limited; Anthropic "overloaded": refused, not processed; held for every lane
SERVER_STATUSES = (500, 502, 503, 504)  # the provider's server failed the request: no completion was returned
RETRY_STATUSES = RATE_STATUSES + SERVER_STATUSES
BACKOFF_S = (2, 4, 8)  # the base wait before each retry (exponential); then the refusal is the call's answer
JITTER = 0.25  # each wait is its base +/- up to a quarter, so slots that failed together do not resend together


def _scope():
    from anvil.rlgym.common import system_scope

    return system_scope()


def rpm_for(provider, model_rpm=None, provider_rpm=None):
    """The rate a request on `provider` is paced at: the Runner setting for the provider, else the model's rpm, else
    DEFAULT_RPM."""
    for v in ((provider_rpm or {}).get(provider), model_rpm):
        try:
            if v and float(v) > 0:
                return float(v)
        except (TypeError, ValueError):
            continue
    return float(DEFAULT_RPM)


def claim(key, rpm):
    """Claim the next slot for `key` at `rpm`; returns the seconds to wait before sending."""
    with _scope() as c:
        return float(
            c.execute(
                "SELECT runs.pacing_claim(%s::text, %s::numeric) w", (key, float(rpm))
            ).fetchone()["w"]
        )


def hold(key, seconds):
    """Nobody on `key` sends for `seconds` more (after a 429 or overload)."""
    with _scope() as c:
        c.execute("SELECT runs.pacing_hold(%s::text, %s::numeric)", (key, float(seconds)))


def wait_turn(provider, rpm, model_key=None, model_rpm=None, sleep=time.sleep):
    """Wait for this request's provider slot (and its model's, when given). Returns the seconds waited."""
    waited = 0.0
    for key, r in ((f"provider:{provider}", rpm), (model_key, model_rpm)):
        if not key or not r:
            continue
        w = min(claim(key, r), MAX_WAIT_S)
        if w > 0:
            sleep(w)
            waited += w
    return waited


def refused_status(exc):
    """The HTTP status of a provider refusal (GymError LIVE_REFUSED, or a judge's provider failure that carries its
    status), or None."""
    details = getattr(exc, "details", None) or {}
    if getattr(exc, "code", None) != "LIVE_REFUSED" and not details.get("provider_refusal"):
        return None
    status = details.get("status")
    return status if isinstance(status, int) else None


def retry_after(exc):
    """The seconds the provider asked us to wait (its Retry-After), or None."""
    value = (getattr(exc, "details", None) or {}).get("retry_after_s")
    return float(value) if isinstance(value, int | float) and value >= 0 else None


def backoff(attempt, asked=None, rand=random.random):
    """The wait before retry `attempt` (0-based): the provider's Retry-After when given (at most MAX_WAIT_S), else the
    exponential base with jitter."""
    if asked is not None:
        return min(float(asked), float(MAX_WAIT_S))
    base = BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)]
    return base * (1 - JITTER + 2 * JITTER * rand())


def send(provider, rpm, call, *, model_key=None, model_rpm=None, retries=None, sleep=time.sleep, shared_hold=True):
    """Send `call()` paced; on a 429, an overload or a server error, wait a backoff and send the same call again (at
    most len(BACKOFF_S) times). A rate limit holds the provider for every lane (`shared_hold`; a caller on its own key
    waits alone). Each refusal is appended to `retries` ({reason, status, waited_s, detail, cost_usd: 0}) so the call
    ledger and the episode show it. Any other error, and an ambiguous one, is raised at once; after the last retry
    the refusal is raised, saying how many retries were sent. The backoffs of one call add up to at most MAX_WAIT_S,
    so the call's reservation (held at least that long) never lapses while it waits. `rpm` None: no pacing."""
    waited = 0.0
    for attempt in range(len(BACKOFF_S) + 1):
        wait_turn(provider, rpm, model_key, model_rpm, sleep=sleep)
        try:
            return call()
        except Exception as exc:
            status = refused_status(exc)
            if status not in RETRY_STATUSES:
                raise
            back = round(backoff(attempt, retry_after(exc)), 3)
            if attempt == len(BACKOFF_S) or waited + back > MAX_WAIT_S:
                if attempt and isinstance(getattr(exc, "message", None), str):
                    exc.message = f"{exc.message} (after {attempt} retries)"
                    exc.args = (exc.message,)
                raise
            waited += back
            rate = status in RATE_STATUSES and shared_hold
            if rate:
                hold(f"provider:{provider}", back)  # the next wait_turn waits it out, with every other lane
            else:
                sleep(back)
            if retries is not None:
                retries.append(
                    {
                        "reason": f"provider answered {status}",
                        "status": status,
                        "waited_s": back,
                        "retry_after": retry_after(exc) is not None,
                        "detail": (f"refused, not processed; every lane on {provider} held {back} s, then sent again"
                                   if rate else f"no completion; this call waited {back} s, then was sent again"),
                        "cost_usd": 0,
                    }
                )
    raise AssertionError("unreachable")
