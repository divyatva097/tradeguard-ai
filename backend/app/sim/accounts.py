"""Deterministic mock trader accounts.

The population is generated from a fixed seed so every service (and every test)
derives the same accounts without coordination. It deliberately contains the
structures the detectors care about: accounts that share a beneficial owner or
a device, market makers with self-trade prevention, new and low-KYC accounts.
"""
from __future__ import annotations

import random

from app.geo import HOME_COUNTRIES

_INITIALS = "ABCDEFGHJKLMNPRSTVW"
_SURNAMES = [
    "Kowalski", "Okafor", "Tanaka", "Moreau", "Schmidt", "Rossi", "Silva", "Novak", "Larsen", "Haddad",
    "Ivanova", "Nakamura", "Fischer", "Costa", "Dubois", "Lindqvist", "Banerjee", "Kim", "Oyelaran", "Petrov",
    "Marchetti", "Alvarez", "Yilmaz", "Reyes", "Hoffman", "Suzuki", "Mensah", "Keller", "Farouk", "Jansen",
]


def _device(rng: random.Random) -> str:
    return "dev-" + "".join(rng.choice("0123456789abcdef") for _ in range(8))


def make_account(index: int, tier: str, rng: random.Random) -> dict:
    """One account. `index` only determines the id (ACC-1001, ACC-1002, ...)."""
    if tier == "retail":
        typical_leverage = rng.choice([2, 3, 5, 8, 10])
        typical_notional = float(rng.choice([500, 800, 1200, 2000, 3500, 5000]))
        kyc = rng.choices([1, 2, 3], weights=[10, 75, 15])[0]
        api_trader = rng.random() < 0.2
        age_days = 3 if rng.random() < 0.04 else rng.randint(30, 1500)
    elif tier == "pro":
        typical_leverage = rng.choice([5, 10, 15, 20])
        typical_notional = float(rng.choice([6000, 12000, 25000, 40000]))
        kyc = rng.choice([2, 3])
        api_trader = True
        age_days = rng.randint(120, 2500)
    else:
        typical_leverage = rng.choice([3, 5, 10])
        typical_notional = float(rng.choice([60000, 120000, 250000]))
        kyc = 3
        api_trader = True
        age_days = rng.randint(365, 3000)
    account_id = f"ACC-{1001 + index}"
    return {
        "id": account_id,
        "owner_id": f"OWN-{1001 + index}",
        "name": f"{rng.choice(_INITIALS)}. {rng.choice(_SURNAMES)}",
        "tier": tier,
        "kyc_level": kyc,
        "home_country": rng.choice(HOME_COUNTRIES),
        "status": "active",
        "flags": {},
        "profile": {
            "typical_leverage": typical_leverage,
            "typical_notional": typical_notional,
            "device_ids": [_device(rng)],
            "market_maker": tier == "institutional",
            "stp_enabled": tier == "institutional",
            "api_trader": api_trader,
            "age_days": age_days,
        },
    }


def generate_accounts(count: int = 60, seed: int = 7) -> dict[str, dict]:
    rng = random.Random(seed)
    count = max(count, 20)
    retail = int(count * 0.70)
    pro = int(count * 0.20)
    accounts: dict[str, dict] = {}
    for index in range(count):
        tier = "retail" if index < retail else "pro" if index < retail + pro else "institutional"
        account = make_account(index, tier, rng)
        accounts[account["id"]] = account

    ids = list(accounts)

    def link_owner(*indexes: int) -> None:
        owner = accounts[ids[indexes[0]]]["owner_id"]
        for i in indexes[1:]:
            accounts[ids[i]]["owner_id"] = owner

    def share_device(*indexes: int) -> None:
        device = accounts[ids[indexes[0]]]["profile"]["device_ids"][0]
        for i in indexes[1:]:
            accounts[ids[i]]["profile"]["device_ids"].append(device)

    link_owner(2, 3)  # two retail accounts, one beneficial owner
    link_owner(10, 11)
    link_owner(14, 15, 16)  # a three-account ring: same owner and the same device
    share_device(14, 15, 16)
    link_owner(retail, retail + 1)  # two pro accounts, one owner
    for i in (2, 3, 10, 11, 14, 15, 16):  # keep the linked retail accounts unremarkable otherwise
        accounts[ids[i]]["kyc_level"] = 2
        accounts[ids[i]]["profile"]["age_days"] = max(accounts[ids[i]]["profile"]["age_days"], 90)
    return accounts


def linked_groups(accounts: dict[str, dict]) -> list[list[str]]:
    """Groups of two or more accounts that share a beneficial owner."""
    by_owner: dict[str, list[str]] = {}
    for account in accounts.values():
        by_owner.setdefault(account["owner_id"], []).append(account["id"])
    return [sorted(group) for group in by_owner.values() if len(group) >= 2]
