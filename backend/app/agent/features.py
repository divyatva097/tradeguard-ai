"""Case features and the embedding used for semantic memory (pgvector).

Human escalation decisions are stored as 256-dim vectors. The embedding is a
weighted feature hash of the case's structured facts: deterministic, free, runs
offline, and two cases are close exactly when they share alert type, variant,
account/counterparties and evidence buckets. `embed()` is the single extension
point if you want to swap in a hosted embedding model later.
"""
from __future__ import annotations

import hashlib
import math

EMBEDDING_DIM = 256

Token = tuple[str, float]


def _bucket(value: float, edges: list[float]) -> str:
    for edge in edges:
        if value < edge:
            return f"<{edge:g}"
    return f">={edges[-1]:g}"


def _exposure_bucket(exposure: float) -> str:
    return str(int(2 * math.log10(max(exposure, 0.0) + 1.0)))


def feature_tokens(alert: dict, account: dict | None) -> list[list]:
    """Weighted tokens describing a case. Returned as [token, weight] pairs (JSON-friendly)."""
    account = account or {}
    profile = account.get("profile", {})
    ev = alert.get("evidence", {})
    kind = alert.get("type", "")
    tokens: list[Token] = [
        (f"type:{kind}", 3.0),
        (f"variant:{alert.get('variant')}", 2.0),
        (f"acct:{alert.get('account_id')}", 2.0),
        (f"tier:{account.get('tier', 'retail')}", 1.0),
        (f"kyc:{account.get('kyc_level', 2)}", 0.5),
        (f"mm:{bool(profile.get('market_maker'))}", 1.0),
        (f"stp:{bool(profile.get('stp_enabled'))}", 0.5),
        (f"exposure:{_exposure_bucket(float(alert.get('exposure_usd') or 0.0))}", 1.0),
    ]
    if kind == "WASH_TRADING":
        pair = "|".join(sorted([str(alert.get("account_id")), str(ev.get("counterparty_id"))]))
        tokens += [
            (f"pair:{pair}", 2.0),
            (f"linked:{bool(ev.get('linked'))}", 1.0),
            (f"round_trips:{_bucket(float(ev.get('round_trips', 0)), [4, 7, 12])}", 1.0),
        ]
    elif kind == "LEVERAGE_SPIKE":
        tokens += [
            (f"over_cap:{bool(ev.get('over_cap'))}", 1.0),
            (f"ratio:{_bucket(float(ev.get('ratio_to_baseline') or 0.0), [3, 5, 10])}", 1.0),
            (f"stress:{bool(ev.get('market_stress'))}", 0.5),
        ]
    elif kind == "GEO_VELOCITY":
        tokens += [
            (f"same_device:{bool(ev.get('same_device'))}", 1.0),
            (f"new_device:{bool(ev.get('new_device'))}", 1.0),
            (f"route:{ev.get('from_country')}>{ev.get('to_country') or ev.get('country')}", 0.5),
        ]
    elif kind == "API_ABUSE":
        tokens += [
            (f"ratio:{_bucket(float(ev.get('ratio_to_limit', 0.0)), [3, 10, 20])}", 1.0),
            (f"orders:{_bucket(float(ev.get('order_endpoint_share', 0.0)), [0.5, 0.8])}", 0.5),
        ]
    elif kind == "SPOOFING":
        tokens += [
            (f"fills:{int(ev.get('opposite_side_fills', 0)) > 0}", 1.0),
            (f"orders:{_bucket(float(ev.get('spoof_orders', 0)), [6, 8, 12])}", 1.0),
            (f"side:{ev.get('dominant_side')}", 0.5),
        ]
    elif kind == "RAPID_FUND_MOVEMENT":
        tokens += [
            (f"new_destination:{bool(ev.get('destination_new'))}", 1.0),
            (f"untraded:{float(ev.get('traded_ratio') or 0.0) == 0.0}", 0.5),
            (f"deposits:{_bucket(float(ev.get('deposits_in_band', 0)), [3, 5])}", 0.5),
        ]
    return [[token, weight] for token, weight in tokens]


def embed(tokens: list[list] | list[Token]) -> list[float]:
    """Signed feature hashing into EMBEDDING_DIM dimensions, L2-normalised."""
    vector = [0.0] * EMBEDDING_DIM
    for token, weight in tokens:
        digest = hashlib.sha256(str(token).encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * float(weight)
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [round(v / norm, 6) for v in vector]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a)) or 1.0
    norm_b = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (norm_a * norm_b)


def vector_literal(vector: list[float]) -> str:
    """pgvector text input format: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"
