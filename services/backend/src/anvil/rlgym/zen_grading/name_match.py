"""Vendored from Studio (simulator names.py and name-variants.v1.json at 614066f0) for the name_relation and
name_score fact expressions; keep both in step with Studio.

The environment's name matching: its own variant dictionary (domain_models/name-variants.v1.json) and a 0-100
score for how closely two names match, as a bank's screening engine scores a watch-list hit.

- Each name is normalised (accents removed, lower case, punctuation and suffixes dropped) and split into tokens.
- Each given-name token is expanded to its dictionary variants (nicknames, spellings and transliterations).
- Tokens are compared as a set, so name order (family name first, or swapped) doesn't lower the score much.
- A double surname matches either surname alone, at a lower score.
- The surname weighs more than the given names: a near miss on the surname (Johnston for Johnson) falls below
  the possible-match threshold even when the given name is a known nickname.

``score(a, b)`` returns (score, how) and ``relation(a, b)`` names the kind of difference, for the name facts.
"""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).parent / "name-variants.v1.json"


@lru_cache
def dictionary() -> dict:
    data = json.loads(PATH.read_text())
    by_kind: dict[str, dict[str, set[str]]] = {"nicknames": {}, "spellings": {}}
    for kind, groups in by_kind.items():
        for group in data[kind]:
            members = {_plain(x) for x in group}
            for m in members:
                groups.setdefault(m, set()).update(members - {m})
    both: dict[str, set[str]] = {}
    for groups in by_kind.values():
        for k, v in groups.items():
            both.setdefault(k, set()).update(v)
    return {"threshold": data["threshold"], "variants": both, "nicknames": by_kind["nicknames"],
            "spellings": by_kind["spellings"], "suffixes": set(data["suffixes"]), "version": data["version"]}


def threshold() -> int:
    return int(dictionary()["threshold"])


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower().strip()


def tokens(name: str) -> list[str]:
    cleaned = "".join(c if c.isalnum() or c.isspace() else " " for c in _plain(name))
    out = [t for t in cleaned.split() if t]
    return [t for t in out if t not in dictionary()["suffixes"]]


def variants(token: str) -> set[str]:
    return {token} | dictionary()["variants"].get(token, set())


def _ratio(a: str, b: str) -> float:
    """1 - 2 * edit distance / longer length (floored at 0): small spelling slips cost a lot."""
    if a == b:
        return 1.0
    m, n = len(a), len(b)
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        cur = [i] + [0] * n
        for j in range(1, n + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
        prev = cur
    return max(0.0, 1 - 2 * prev[n] / max(m, n))


def _token_match(a: str, b: str) -> tuple[float, str]:
    if a == b:
        return 1.0, "exact"
    if b in variants(a) or a in variants(b):
        return 0.95, "variant"
    if len(a) == 1 or len(b) == 1:  # an initial
        return (0.9, "initial") if a[0] == b[0] else (0.0, "other")
    return _ratio(a, b), "spelling"


def score(a: str, b: str) -> tuple[int, str]:
    """How closely two names match, 0-100, and how (exact, variant, order, double_surname, initial, spelling)."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0, "none"
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    used: set[int] = set()
    parts: list[tuple[float, str]] = []
    for i, t in enumerate(short):
        best, how, at = 0.0, "other", None
        for j, u in enumerate(long_):
            if j in used:
                continue
            s, k = _token_match(t, u)
            if s > best:
                best, how, at = s, k, j
        if at is not None:
            used.add(at)
        weight = 0.6 if i == len(short) - 1 else 0.4 / max(1, len(short) - 1)  # the last token is the surname
        parts.append((best * weight, how))
    total = sum(p for p, _ in parts)
    hows = {h for _, h in parts}
    kind = "exact" if hows == {"exact"} else next((h for h in ("variant", "initial", "spelling") if h in hows), "other")
    order_changed = [x for x in ta if x in tb] != [x for x in tb if x in ta]
    if kind == "exact" and order_changed:
        total, kind = total * 0.97, "order"
    extra = len(long_) - len(short)
    if extra:  # a token one name has and the other doesn't (a double surname, a middle name)
        total *= 0.93 if extra == 1 else 0.85
        if kind == "exact":
            kind = "double_surname" if extra == 1 else "partial"
    return round(total * 100), kind


def relation(a: str, b: str, former: str | None = None) -> str:
    """The kind of difference between two names of one person, for the name facts."""
    ta, tb = tokens(a), tokens(b)
    pa, pb = _plain(a).split(), _plain(b).split()
    if ta == tb:
        if a.strip().lower().split() == b.strip().lower().split():
            return "same"
        if len(pa) != len(pb):
            return "suffix"
        return "accent"
    if sorted(ta) == sorted(tb):
        return "swapped"
    if former:
        tf = tokens(former)
        if tf and ta[-1:] == tf[-1:] and tb[:-1] == ta[:-1] or tf and tb[-1:] == tf[-1:] and ta[:-1] == tb[:-1]:
            return "maiden_married"
    pairs = list(zip(ta, tb, strict=False))
    if len(ta) == len(tb) and all(x == y or (len(x) == 1 or len(y) == 1) and x[0] == y[0] for x, y in pairs):
        return "middle_initial"
    if abs(len(ta) - len(tb)) == 1 and (set(ta) <= set(tb) or set(tb) <= set(ta)):
        extra = (set(ta) ^ set(tb)).pop() if set(ta) ^ set(tb) else ""
        if len(extra) == 1:
            return "middle_initial"
        return "double_surname" if ta[0] == tb[0] else "other"
    if len(ta) == len(tb) and sum(x != y for x, y in zip(ta, tb, strict=False)) == 1:
        x, y = next((x, y) for x, y in zip(ta, tb, strict=False) if x != y)
        if y in dictionary()["spellings"].get(x, set()):
            return "transliteration"
        if y in dictionary()["nicknames"].get(x, set()):
            return "nickname"
    if all(_plain(x) == _plain(y) for x, y in zip(ta, tb, strict=False)) and len(ta) == len(tb):
        return "accent"
    return "other"


def _given_variant(token: str, kind: str) -> str | None:
    groups = dictionary()["nicknames" if kind == "nickname" else "spellings"]
    options = sorted(groups.get(token, set()))
    return options[0] if options else None


def variant(name: str, kind: str) -> str:
    """A form of ``name`` that differs in exactly the way ``kind`` says (for Data Studio's deliberate cases):
    same, accent, suffix, middle_initial, double_surname, swapped, nickname, transliteration, other."""
    parts = name.split()
    if kind == "same" or len(parts) < 2:
        return name
    first, last = parts[0], parts[-1]
    if kind == "accent":
        swaps = str.maketrans({"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "n": "ñ"})
        return " ".join([*parts[:-1], last[0] + last[1:].translate(swaps)])
    if kind == "suffix":
        return f"{name} Jr."
    if kind == "middle_initial":
        return f"{first} {chr(65 + len(last) % 26)}. {' '.join(parts[1:])}" if len(parts) == 2 else \
            " ".join([first, parts[1][0] + ".", *parts[2:]])
    if kind == "double_surname":
        return f"{name} {'Garcia' if last.lower() != 'garcia' else 'Lopez'}"
    if kind == "swapped":
        return " ".join([last, *parts[1:-1], first])
    if kind in ("nickname", "transliteration"):
        alt = _given_variant(_plain(first), kind)
        if alt is None:
            group = "nicknames" if kind == "nickname" else "spellings"
            key = next(iter(sorted(dictionary()[group])))
            return " ".join([key.title(), *parts[1:]])
        return " ".join([alt.title(), *parts[1:]])
    if kind == "maiden_married":
        return " ".join([*parts[:-1], "Whitfield" if last.lower() != "whitfield" else "Ashby"])
    return f"{'Zed' if first.lower() != 'zed' else 'Quin'} {'Okonkwo' if last.lower() != 'okonkwo' else 'Varga'}"


def variant_scoring(name: str, target: float) -> str:
    """A name that scores near ``target`` against ``name``: a dictionary variant for a possible match, a near miss
    on the surname just below the threshold, or an unrelated name."""
    parts = name.split()
    if target >= threshold():
        for kind in ("nickname", "transliteration", "swapped"):
            candidate = variant(name, kind)
            if candidate != name and score(name, candidate)[0] >= threshold():
                return candidate
        return name
    if target >= 60 and len(parts) >= 2:  # a near miss: a known variant of the given name, the surname a letter off
        last = parts[-1]
        nears = [last[:i] + "t" + last[i:] for i in range(len(last) - 2, 0, -1)]
        nears += [last[:i] + "st" + last[i:] for i in range(len(last) - 2, 0, -1)]
        for near in nears:
            for first in (variant(name, "nickname").split()[0], parts[0]):
                candidate = " ".join([first, *parts[1:-1], near])
                if 60 <= score(name, candidate)[0] < threshold():
                    return candidate
    return variant(name, "other")
