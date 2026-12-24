"""Shared RFC 8785 hashes for OpenEnv reset content."""

import hashlib
import json
import math

EXCLUDED = {"template": (("workflow", "layout"),)}
MAX_SAFE = 2**53 - 1


class CanonicalError(ValueError):
    pass


def _number(x):
    if isinstance(x, bool):  # pragma: no cover - bool is handled before
        raise CanonicalError("bool is not a number")
    if isinstance(x, int):
        if abs(x) > MAX_SAFE:
            raise CanonicalError(f"unsafe integer {x}: |n| must be <= 2^53-1")
        return str(x)
    if not math.isfinite(x):
        raise CanonicalError(f"{x} is not a finite number")
    if abs(x) > MAX_SAFE:
        raise CanonicalError(f"unsafe number {x!r}: |n| must be <= 2^53-1")
    if x == 0:
        return "0"  # -0 serializes as 0
    # ES6 Number.prototype.toString on the shortest round-trip digits (ECMA-262 7.1.12.1).
    sign = "-" if x < 0 else ""
    mantissa, _, exp = repr(abs(x)).partition("e")
    whole, _, frac = mantissa.partition(".")
    digits = (whole + frac).lstrip("0")
    point = len(whole) + (int(exp) if exp else 0)  # decimal point position relative to whole+frac
    lead = len(whole + frac) - len((whole + frac).lstrip("0"))
    n = point - lead  # value = 0.<digits> × 10^n
    digits = digits.rstrip("0") or "0"
    k = len(digits)
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        out = (
            digits[0]
            + ("." + digits[1:] if k > 1 else "")
            + "e"
            + ("+" if e >= 0 else "-")
            + str(abs(e))
        )
    return sign + out


def canonical(value):
    """RFC 8785 canonical JSON text of a JSON value (object keys sorted by UTF-16 code units, no whitespace)."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical(v) for v in value) + "]"
    if isinstance(value, dict):
        for k in value:
            if not isinstance(k, str):
                raise CanonicalError("object keys must be strings")
        keys = sorted(value, key=lambda k: k.encode("utf-16-be"))
        return (
            "{"
            + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canonical(value[k]) for k in keys)
            + "}"
        )
    raise CanonicalError(f"{type(value).__name__} is not a JSON value")


def _without(body, paths):
    if not paths or not isinstance(body, dict):
        return body
    out = json.loads(json.dumps(body))
    for path in paths:
        node = out
        for part in path[:-1]:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(path[-1], None)
    return out


def content_sha256(body, content_type=None):
    """The shared content hash of a body (with its type's exclusions)."""
    text = canonical(_without(body, EXCLUDED.get(content_type)))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
