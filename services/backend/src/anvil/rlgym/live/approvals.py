"""Live approvals: the owner's written permission for one provider and model, with caps (migration 052).

An approval names the exact provider, model id (and, for Hugging Face, the pinned revision), what it may be used for
(agent, judge, generator, probe, key_test), a per-run cap and a total cap in USD, the input and output prices per
million tokens the approver verified, who approved, and when it expires. It is final; it can only be revoked.

- Only a person with the Admin profile records one. The scoped local pilot can use REQ-I6 single-operator approval.
- Admission refuses a live run without a matching, unexpired, unrevoked approval, or when its worst-case estimate
  exceeds the per-run cap or what is left of the total cap.
- Every live call is written to `systems.live_calls` with its tokens and cost (an ambiguous call at its maximum cost).
  A run stops before a call whose maximum cost would cross either cap.
"""

import datetime as dt
from decimal import Decimal

from psycopg.types.json import Jsonb

from anvil import config
from anvil.rlgym.common import GymError, audit, new_id, require
from anvil.rlgym.live import scripted_ledger
from anvil.rlgym.live.gateway import PROVIDERS

USES = ("agent", "judge", "generator", "probe", "key_test")
MAX_DAYS = 31
SINGLE_OPERATOR_LABEL = "single-operator approval (REQ-I6)"

# Prompt caching and prompt tiers (migration 074). All optional: an approval without them prices as before.
#   price_cache_write / price_cache_read: what one cached token costs to write and to read, per MTok.
#   tier_threshold_tokens + the *_above prices: a provider that prices a whole call higher once its prompt (uncached +
#   cache writes + cache reads) is over the threshold (Claude Haiku 5.5: $0.10 / $0.50 per MTok at 100K tokens or
#   fewer, $0.50 / $2.50 above; claude-api skill shared/models.md; the approver verifies against the live pricing page).
# When a cache price isn't recorded the meter never under-counts: a write at 1.25x the input price (the 5-minute TTL
# write multiplier) and a read at the full input price (the docs give about 0.1x). Source: claude-api skill
# shared/prompt-caching.md, "Economics".
CACHE_WRITE_FALLBACK = Decimal("1.25")
PRICE_FIELDS = (
    "price_in_per_mtok_usd",
    "price_out_per_mtok_usd",
    "price_cache_write_per_mtok_usd",
    "price_cache_read_per_mtok_usd",
    "price_in_above_per_mtok_usd",
    "price_out_above_per_mtok_usd",
    "price_cache_write_above_per_mtok_usd",
    "price_cache_read_above_per_mtok_usd",
)
REQUIRED_PRICES = ("price_in_per_mtok_usd", "price_out_per_mtok_usd")
# A dedicated endpoint (Hugging Face Inference Endpoint) is billed per hour of uptime, not per token (migration 075).
# With price_per_hour_usd a call costs the wall time since the episode's previous call x the hourly price (an episode
# costs its wall time), plus any per-token prices. Uptime outside runs (idle, warm-up) is the provider's bill, not
# metered here.
HOURLY_FIELD = "price_per_hour_usd"


def price_fields(body):
    """The approval's prices, validated: in and out required; cache and tier prices optional; a tier threshold needs
    the input and output prices above it."""
    out = {}
    for name in PRICE_FIELDS:
        raw = body.get(name)
        if raw is None or raw == "":
            require(
                name not in REQUIRED_PRICES, "VALIDATION_FAILED", f"{name} is required", field=name
            )
            out[name] = None
            continue
        try:
            out[name] = Decimal(str(raw))
        except Exception:
            raise GymError(
                "VALIDATION_FAILED", f"{name} must be a number", {"field": name}
            ) from None
        require(out[name] >= 0, "VALIDATION_FAILED", f"{name} must not be negative", field=name)
    raw = body.get(HOURLY_FIELD)
    if raw is None or raw == "":
        out[HOURLY_FIELD] = None
    else:
        try:
            out[HOURLY_FIELD] = Decimal(str(raw))
        except Exception:
            raise GymError(
                "VALIDATION_FAILED", f"{HOURLY_FIELD} must be a number", {"field": HOURLY_FIELD}
            ) from None
        require(
            out[HOURLY_FIELD] >= 0,
            "VALIDATION_FAILED",
            f"{HOURLY_FIELD} must not be negative",
            field=HOURLY_FIELD,
        )
    t = body.get("tier_threshold_tokens")
    if t is None or t == "":
        out["tier_threshold_tokens"] = None
        above = [n for n in PRICE_FIELDS if "_above_" in n and out[n] is not None]
        require(
            not above,
            "VALIDATION_FAILED",
            "Prices above a tier need the tier threshold (prompt tokens)",
            field="tier_threshold_tokens",
        )
    else:
        require(
            isinstance(t, int) and not isinstance(t, bool) and t > 0,
            "VALIDATION_FAILED",
            "tier_threshold_tokens is a whole number of prompt tokens above 0",
            field="tier_threshold_tokens",
        )
        for n in ("price_in_above_per_mtok_usd", "price_out_above_per_mtok_usd"):
            require(
                out[n] is not None,
                "VALIDATION_FAILED",
                f"{n} is required with a tier threshold",
                field=n,
            )
        out["tier_threshold_tokens"] = t
    return out


def _d(v):
    return None if v is None else Decimal(str(v))


def _tier(a, above):
    """(in, out, cache write, cache read) per MTok for one tier."""
    sfx = "_above" if above else ""
    pin = _d(a.get(f"price_in{sfx}_per_mtok_usd"))
    pout = _d(a.get(f"price_out{sfx}_per_mtok_usd"))
    write = _d(a.get(f"price_cache_write{sfx}_per_mtok_usd"))
    read = _d(a.get(f"price_cache_read{sfx}_per_mtok_usd"))
    return (
        pin,
        pout,
        write if write is not None else pin * CACHE_WRITE_FALLBACK,
        read if read is not None else pin,
    )


def _tiers(a):
    return [_tier(a, False)] + ([_tier(a, True)] if a.get("tier_threshold_tokens") else [])


def _hourly(a, seconds):
    hourly = a.get(HOURLY_FIELD)
    if hourly is None or not seconds:
        return Decimal(0)
    return Decimal(str(hourly)) * Decimal(str(round(float(seconds), 3))) / Decimal(3600)


# The idle tail: after a run's last call an endpoint keeps billing until it scales to zero (HF's default: 15 minutes).
IDLE_TAIL_S = 900


def uptime_cost(a, seconds):
    """USD for `seconds` of an hourly-priced endpoint's uptime (0 for a token-priced approval)."""
    return _hourly(a, seconds)


def uptime_reserve(a, wakes):
    """Admission's reserve for an hourly endpoint on top of the episodes' projection: the idle tail, and with
    scale-to-zero (`wakes`) one full wake."""
    from anvil.rlgym.live.gateway import WAKE_MAX_S

    return uptime_cost(a, (WAKE_MAX_S if wakes else 0) + IDLE_TAIL_S) if a else Decimal(0)


def record_uptime(
    c, ws, a, seconds, *, note, run_id=None, episode_id=None, estimate=False, reservation=None
):
    """An uptime line (use 'uptime'): a wake, or the idle tail (status 'estimate'). Charged to the run and the caps."""
    cost = uptime_cost(a, seconds)
    record(
        c,
        ws,
        a,
        "uptime",
        "estimate" if estimate else "ok",
        cost=cost,
        run_id=run_id,
        episode_id=episode_id,
        note=note,
        reservation=reservation,
    )
    return cost


def call_cost(a, completion, elapsed_s=None):
    """USD for one answered call at the approval's prices: uncached input, cache writes, cache reads and output, in
    the tier its prompt falls in; plus, for an hourly-priced endpoint, `elapsed_s` of its uptime."""
    write = int(getattr(completion, "cache_write_tokens", 0) or 0)
    read = int(getattr(completion, "cache_read_tokens", 0) or 0)
    prompt = completion.tokens_in + write + read
    threshold = a.get("tier_threshold_tokens")
    pin, pout, pw, pr = _tier(a, bool(threshold) and prompt > int(threshold))
    return (
        Decimal(completion.tokens_in) * pin
        + Decimal(write) * pw
        + Decimal(read) * pr
        + Decimal(completion.tokens_out) * pout
    ) / Decimal(1_000_000) + _hourly(a, elapsed_s)


def _now():
    return dt.datetime.now(dt.UTC)


def create(ctx, body):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Only an Admin records a live approval")
    provider = body.get("provider")
    require(provider in PROVIDERS, "VALIDATION_FAILED", "Unknown live provider", field="provider")
    model_id = (body.get("model_id") or "").strip()
    require(model_id, "VALIDATION_FAILED", "The exact model id is required", field="model_id")
    uses = body.get("uses") or ["agent"]
    require(
        isinstance(uses, list) and uses and all(u in USES for u in uses),
        "VALIDATION_FAILED",
        f"uses must be some of {list(USES)}",
        field="uses",
    )
    prices = price_fields(body)
    nums = {}
    for name in ("per_run_cap_usd", "total_cap_usd"):
        try:
            nums[name] = Decimal(str(body.get(name)))
        except Exception:
            raise GymError(
                "VALIDATION_FAILED", f"{name} must be a number", {"field": name}
            ) from None
        require(nums[name] >= 0, "VALIDATION_FAILED", f"{name} must not be negative", field=name)
    require(
        nums["per_run_cap_usd"] > 0,
        "VALIDATION_FAILED",
        "The per-run cap must be above 0",
        field="per_run_cap_usd",
    )
    require(
        nums["total_cap_usd"] >= nums["per_run_cap_usd"],
        "VALIDATION_FAILED",
        "The total cap must be at least the per-run cap",
        field="total_cap_usd",
    )
    note = (body.get("prices_note") or "").strip()
    require(
        note,
        "VALIDATION_FAILED",
        "Say where and when the prices were verified (prices change)",
        field="prices_note",
    )
    try:
        expires = dt.datetime.fromisoformat(body.get("expires_at"))
    except (TypeError, ValueError):
        raise GymError(
            "VALIDATION_FAILED", "expires_at must be an ISO date-time", {"field": "expires_at"}
        ) from None
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=dt.UTC)
    require(
        _now() < expires <= _now() + dt.timedelta(days=MAX_DAYS),
        "VALIDATION_FAILED",
        f"An approval expires in the future and within {MAX_DAYS} days",
        field="expires_at",
    )
    revision = body.get("hf_revision")
    if provider == "huggingface":
        require(
            isinstance(revision, str) and len(revision) == 40,
            "VALIDATION_FAILED",
            "Pin the Hugging Face revision (40-character commit hash)",
            field="hf_revision",
        )
    aid = new_id("la-")
    operator_mode = "single_operator" if config.single_operator_live(ctx.ws) else "dual_control"
    label = {"approval_label": SINGLE_OPERATOR_LABEL} if operator_mode == "single_operator" else {}
    row = ctx.c.execute(
        """INSERT INTO systems.live_approvals(id,workspace_id,provider,model_id,hf_revision,uses,per_run_cap_usd,total_cap_usd,
             price_in_per_mtok_usd,price_out_per_mtok_usd,prices_note,approved_by,expires_at,
             price_cache_write_per_mtok_usd,price_cache_read_per_mtok_usd,tier_threshold_tokens,
             price_in_above_per_mtok_usd,price_out_above_per_mtok_usd,price_cache_write_above_per_mtok_usd,
             price_cache_read_above_per_mtok_usd,price_per_hour_usd,approval_mode)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            aid,
            ctx.ws,
            provider,
            model_id,
            revision if provider == "huggingface" else None,
            uses,
            nums["per_run_cap_usd"],
            nums["total_cap_usd"],
            prices["price_in_per_mtok_usd"],
            prices["price_out_per_mtok_usd"],
            note,
            ctx.actor.id,
            expires,
            prices["price_cache_write_per_mtok_usd"],
            prices["price_cache_read_per_mtok_usd"],
            prices["tier_threshold_tokens"],
            prices["price_in_above_per_mtok_usd"],
            prices["price_out_above_per_mtok_usd"],
            prices["price_cache_write_above_per_mtok_usd"],
            prices["price_cache_read_above_per_mtok_usd"],
            prices[HOURLY_FIELD],
            operator_mode,
        ),
    ).fetchone()
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "live_approval.recorded",
        aid,
        details={"provider": provider, "model_id": model_id, **label},
    )
    return view(ctx.c, ctx.ws, row)


def revoke(ctx, aid, body):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Only an Admin revokes a live approval")
    reason = (body.get("reason") or "").strip()
    require(reason, "VALIDATION_FAILED", "A reason is required", field="reason")
    row = ctx.c.execute(
        """UPDATE systems.live_approvals SET revoked_at=now(), revoked_by=%s, revoke_reason=%s
           WHERE workspace_id=%s AND id=%s AND revoked_at IS NULL RETURNING *""",
        (ctx.actor.id, reason, ctx.ws, aid),
    ).fetchone()
    require(row, "NOT_FOUND", "No active approval with that id")
    audit(ctx.c, ctx.ws, ctx.actor, "live_approval.revoked", aid, details={"reason": reason})
    return view(ctx.c, ctx.ws, row)


def spent(c, ws, aid, run_id=None):
    sql = "SELECT coalesce(sum(cost_usd),0) s FROM systems.live_calls WHERE workspace_id=%s AND approval_id=%s"
    params = [ws, aid]
    if run_id:
        sql += " AND run_id=%s"
        params.append(run_id)
    return Decimal(str(c.execute(sql, params).fetchone()["s"]))


def view(c, ws, row):
    used = spent(c, ws, row["id"])
    active = row["revoked_at"] is None and row["expires_at"] > _now()
    return {
        **row,
        **(
            {"approval_label": SINGLE_OPERATOR_LABEL}
            if row.get("approval_mode") == "single_operator"
            else {}
        ),
        "spent_usd": used,
        "remaining_usd": max(Decimal(0), Decimal(str(row["total_cap_usd"])) - used),
        "state": "revoked" if row["revoked_at"] else ("active" if active else "expired"),
    }


def list_all(c, ws):
    rows = c.execute(
        "SELECT * FROM systems.live_approvals WHERE workspace_id=%s ORDER BY approved_at DESC",
        (ws,),
    ).fetchall()
    return [view(c, ws, r) for r in rows]


def find(c, ws, provider, model_id, use, hf_revision=None):
    """The newest active approval matching exactly, or None."""
    rows = c.execute(
        """SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND provider=%s AND model_id=%s
             AND %s = ANY(uses) AND revoked_at IS NULL AND expires_at > now()
             AND (provider <> 'huggingface' OR hf_revision=%s)
           ORDER BY approved_at DESC""",
        (ws, provider, model_id, use, hf_revision),
    ).fetchall()
    return rows[0] if rows else None


def require_for(
    c,
    ws,
    provider,
    model_id,
    use,
    *,
    hf_revision=None,
    estimate_usd=None,
    run_id=None,
):
    """The approval a live action uses, or ADMISSION_REFUSED with the reason."""
    a = find(c, ws, provider, model_id, use, hf_revision)
    if not a:
        raise GymError(
            "ADMISSION_REFUSED",
            f"No active live approval for {provider} {model_id} ({use})",
            {"provider": provider, "model_id": model_id, "use": use},
        )
    if estimate_usd is not None:
        left = Decimal(str(a["total_cap_usd"])) - spent(c, ws, a["id"])
        if Decimal(str(estimate_usd)) > Decimal(str(a["per_run_cap_usd"])):
            raise GymError(
                "ADMISSION_REFUSED",
                f"Estimated ${estimate_usd} is above the per-run cap ${a['per_run_cap_usd']}",
                {"approval": a["id"]},
            )
        if Decimal(str(estimate_usd)) > left:
            raise GymError(
                "ADMISSION_REFUSED",
                f"Estimated ${estimate_usd} is above what is left of the total cap (${left})",
                {"approval": a["id"]},
            )
    return a


def max_cost(a, tokens_in, max_out, caching=False, timeout_s=None):
    """The most one call can cost (the cap check and an ambiguous call): every input token at the dearest input price
    of any tier (with `caching`, the cache-write price too), and the output at the dearest output price. Without tiers
    or caching this is the approval's single prices, as before."""
    tiers = _tiers(a)
    pin = max(max(t[0], t[2]) if caching else t[0] for t in tiers)
    pout = max(t[1] for t in tiers)
    # An hourly endpoint: at most the call's timeout of uptime (the time since the last call is metered as it passes).
    return (Decimal(tokens_in) * pin + Decimal(max_out) * pout) / Decimal(1_000_000) + _hourly(
        a, timeout_s
    )


def held(c, ws, aid=None, run_id=None, system_id=None):
    """Open holds for an approval, run or lane. Dispatched holds remain reserved until settled."""
    sql = (
        "SELECT coalesce(sum(amount_usd),0) s FROM systems.live_reservations WHERE workspace_id=%s "
        "AND settled_at IS NULL AND (attempt_try IS NOT NULL OR expires_at > clock_timestamp())"
    )
    params = [ws]
    for col, v in (("approval_id", aid), ("run_id", run_id), ("system_id", system_id)):
        if v is not None:
            sql += f" AND {col}=%s"
            params.append(v)
    return Decimal(str(c.execute(sql, params).fetchone()["s"]))


def room(c, ws, a, run_id, next_max):
    """Whether one more call (its maximum cost) stays within the run cap and the total cap, counting what concurrent
    callers have reserved. A read only: a paid call reserves (reserve) instead."""
    run_left = Decimal(str(a["per_run_cap_usd"])) - (
        spent(c, ws, a["id"], run_id) + held(c, ws, a["id"], run_id) if run_id else Decimal(0)
    )
    total_left = Decimal(str(a["total_cap_usd"])) - spent(c, ws, a["id"]) - held(c, ws, a["id"])
    return next_max <= run_left and next_max <= total_left


def _run_spent(c, ws, run_id, system_id=None):
    """Recorded spend of a run (every approval), or of one lane (its episodes' calls)."""
    if system_id is None:
        return Decimal(
            str(
                c.execute(
                    "SELECT coalesce(sum(cost_usd),0) s FROM systems.live_calls WHERE workspace_id=%s AND run_id=%s",
                    (ws, run_id),
                ).fetchone()["s"]
            )
        )
    return Decimal(
        str(
            c.execute(
                """SELECT coalesce(sum(l.cost_usd),0) s FROM systems.live_calls l JOIN runs.episodes e ON e.id=l.episode_id
                   WHERE l.workspace_id=%s AND l.run_id=%s AND e.system_id=%s""",
                (ws, run_id, system_id),
            ).fetchone()["s"]
        )
    )


def lane_share(budget, caps, mine):
    """E-017 budget fairness: a lane may use up to its own approval's per-run cap, scaled down so the shares of all the
    run's live lanes fit in the run budget together. No lane can starve another. `caps`: every live lane's per-run cap;
    `mine`: this lane's."""
    budget, mine = Decimal(str(budget)), Decimal(str(mine))
    total = sum((Decimal(str(x)) for x in caps), Decimal(0))
    if total <= budget or total == 0:
        return mine
    return (mine * budget / total).quantize(Decimal("0.000001"))


def reserve(
    ws,
    a,
    amount,
    use,
    *,
    run_id=None,
    episode_id=None,
    system_id=None,
    hold_s=600,
    lane_caps=None,
    run_budget=True,
):
    """E-017: reserve a paid call's ceiling before sending it, in its own short transaction, under a row lock on the
    approval (then the run), so concurrent lanes, scorers, the generator and probes can never cross a cap together.
    Checks: the approval's total cap and per-run cap; with a run and `run_budget` (the agent's own calls and wakes),
    the run budget; with a lane (system_id and lane_caps), its pinned allocation or legacy fair share. Judge calls in scoring
    check their own approval's caps only (run_budget=False), as before. Returns the reservation id, or None when a cap has no room (the
    caller doesn't send). The reservation counts until settled (settle, in the transaction that records the call's
    real cost) or until it expires (a call that crashed)."""
    from anvil.rlgym.common import system_scope

    amount = Decimal(str(amount))
    with system_scope(ws) as c:
        a = c.execute(
            "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s FOR UPDATE",
            (ws, a["id"]),
        ).fetchone()
        if not a or a["revoked_at"] is not None or a["expires_at"] <= _now():
            return None
        total_left = Decimal(str(a["total_cap_usd"])) - spent(c, ws, a["id"]) - held(c, ws, a["id"])
        if amount > total_left:
            return None
        if run_id:
            run_left = (
                Decimal(str(a["per_run_cap_usd"]))
                - spent(c, ws, a["id"], run_id)
                - held(c, ws, a["id"], run_id)
            )
            if amount > run_left:
                return None
        if run_id and run_budget:
            run = c.execute(
                "SELECT budget_usd FROM runs.runs WHERE workspace_id=%s AND id=%s FOR UPDATE",
                (ws, run_id),
            ).fetchone()
            if run is not None:
                budget = Decimal(str(run["budget_usd"]))
                if amount > budget - _run_spent(c, ws, run_id) - held(c, ws, run_id=run_id):
                    return None
                if system_id is not None and lane_caps:
                    share = (
                        Decimal(lane_caps.get(system_id, "0"))
                        if isinstance(lane_caps, dict)
                        else lane_share(budget, lane_caps, a["per_run_cap_usd"])
                    )
                    used = _run_spent(c, ws, run_id, system_id) + held(
                        c, ws, run_id=run_id, system_id=system_id
                    )
                    if amount > share - used:
                        return None
        return c.execute(
            """INSERT INTO systems.live_reservations(workspace_id,approval_id,use,run_id,episode_id,system_id,amount_usd,
               expires_at) VALUES(%s,%s,%s,%s,%s,%s,%s,clock_timestamp() + make_interval(secs => %s)) RETURNING id""",
            (ws, a["id"], use, run_id, episode_id, system_id, amount, int(hold_s)),
        ).fetchone()["id"]


def settle(c, ws, reservation_id):
    """Release a hold once. A late settlement cannot add a second ledger entry."""
    if reservation_id is None:
        return True
    return (
        c.execute(
            """UPDATE systems.live_reservations SET settled_at=clock_timestamp()
           WHERE workspace_id=%s AND id=%s AND settled_at IS NULL""",
            (ws, reservation_id),
        ).rowcount
        == 1
    )


def record(
    c,
    ws,
    a,
    use,
    status,
    *,
    completion=None,
    cost=None,
    run_id=None,
    episode_id=None,
    note=None,
    reservation=None,
    episode_try=None,
    report_usage=None,
    scripted_turn: scripted_ledger.ScriptedTurn | None = None,
):
    if scripted_turn is not None:
        require(
            isinstance(scripted_turn, scripted_ledger.ScriptedTurn)
            and a is None
            and use == "agent"
            and status == "ok"
            and bool(run_id and episode_id)
            and all(
                item is None
                for item in (completion, cost, note, reservation, episode_try, report_usage)
            ),
            "CONTENT_BLOCKED",
            "Scripted usage cannot have a live approval, charge or reservation",
        )
        estimate = call_cost(scripted_turn.price.prices(), scripted_turn)
        scripted_ledger.append(c, ws, run_id, episode_id, scripted_turn, estimate)
        return
    # E-017: the line and the release of its reservation commit together (never a gap where neither counts).
    if not settle(c, ws, reservation):
        return
    usage = report_usage if report_usage is not None else getattr(completion, "report_usage", None)
    c.execute(
        """INSERT INTO systems.live_calls(workspace_id,approval_id,use,run_id,episode_id,provider,model_id,request_id,status,
             tokens_in,tokens_out,cost_usd,note,cache_write_tokens,cache_read_tokens,episode_try,report_usage)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            ws,
            a["id"],
            use,
            run_id,
            episode_id,
            a["provider"],
            a["model_id"],
            completion.request_id if completion else None,
            status,
            completion.tokens_in if completion else 0,
            completion.tokens_out if completion else 0,
            cost or 0,
            (note or "")[:300] or None,
            int(getattr(completion, "cache_write_tokens", 0) or 0) if completion else 0,
            int(getattr(completion, "cache_read_tokens", 0) or 0) if completion else 0,
            episode_try,
            Jsonb(usage) if usage is not None else None,
        ),
    )
