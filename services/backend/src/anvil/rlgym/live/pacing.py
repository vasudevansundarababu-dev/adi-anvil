"""E-017: provider-level pacing and backoff, shared by every lane, scorer and process on one database.

Opus and Haiku share one Anthropic account, so lanes on the same provider can interfere: each paid request first
claims the next free slot of its provider (and of its own model), spaced at the requests per minute allowed. The slot
is a time in the database (runs.pacing_claim), so threads and processes agree. After a 429 (rate limited) or an
overload answer, the provider is held for a backoff, and the request is sent again: the provider refused it, so
nothing was processed or billed (ambiguous dispatch is never retried; that rule is unchanged).

The provider's rpm is the workspace's Runner setting when stated; otherwise the calling model's own rpm, so a shared
account is paced at the strictest model using it; otherwise DEFAULT_RPM.
"""

import time

DEFAULT_RPM = 30
MAX_WAIT_S = 180  # the most a request waits for its slot plus backoffs; reservations are held at least this long
RETRY_STATUSES = (429, 529)  # rate limited; Anthropic "overloaded": refused, not processed
BACKOFF_S = (5, 15, 45)  # one retry after each; then the refusal is the call's answer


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
    """The HTTP status of a provider refusal (GymError LIVE_REFUSED), or None."""
    if getattr(exc, "code", None) != "LIVE_REFUSED":
        return None
    status = (getattr(exc, "details", None) or {}).get("status")
    return status if isinstance(status, int) else None


def send(provider, rpm, call, *, model_key=None, model_rpm=None, retries=None, sleep=time.sleep):
    """Send `call()` paced; on a 429 or overload, hold the provider for a backoff and send again (at most
    len(BACKOFF_S) times). Each refusal is appended to `retries` ({reason, detail, cost_usd: 0}) so the call ledger
    shows it. Any other error, and an ambiguous one, is raised at once."""
    for attempt in range(len(BACKOFF_S) + 1):
        wait_turn(provider, rpm, model_key, model_rpm, sleep=sleep)
        try:
            return call()
        except Exception as exc:
            status = refused_status(exc)
            if status not in RETRY_STATUSES or attempt == len(BACKOFF_S):
                raise
            back = BACKOFF_S[attempt]
            hold(f"provider:{provider}", back)
            if retries is not None:
                retries.append(
                    {
                        "reason": f"provider answered {status}",
                        "detail": f"refused, not processed; every lane on {provider} held {back} s, then sent again",
                        "cost_usd": 0,
                    }
                )
    raise AssertionError("unreachable")
