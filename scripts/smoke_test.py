#!/usr/bin/env python3
"""End-to-end smoke test against a running backend. Standard library only.

    python scripts/smoke_test.py http://localhost:8000

It waits for the API, triggers a chaos scenario, and checks that alerts flow all
the way through: detectors -> queue -> agent -> database -> API, including one
human review. CI runs it against real Postgres + Redis; run it yourself after
`docker compose up` or against your deployed URL.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")


def call(path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method="POST" if body is not None else "GET")
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - URL given by the operator
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except ValueError:
            return exc.code, {}


def step(message: str) -> None:
    print(f"  ok  {message}", flush=True)


def fail(message: str) -> None:
    print(f"FAIL  {message}", flush=True)
    sys.exit(1)


def main() -> None:
    print(f"Smoke-testing {BASE}")
    deadline = time.time() + 90
    while True:
        try:
            status, health = call("/health")
            if status == 200 and health.get("status") == "ok":
                break
        except Exception:
            pass
        if time.time() > deadline:
            fail("the API did not become healthy within 90 seconds")
        time.sleep(2)
    step(f"/health is up (role={health.get('role')})")

    status, system = call("/api/system")
    if status != 200:
        fail(f"/api/system returned {status}")
    step(f"store={system['store']} bus={system['bus']} llm={'on' if system['llm']['enabled'] else 'rules only'} "
         f"slack={'on' if system['slack'] else 'off'}")

    status, snapshot = call("/api/snapshot")
    if status != 200 or snapshot.get("type") != "snapshot":
        fail(f"/api/snapshot returned {status}")
    step("dashboard snapshot served")

    time.sleep(2)  # let the ingestor subscribe before the scenario fires
    status, chaos = call("/api/chaos", {"scenario": "market_manipulation"})
    if status == 429:
        step("chaos scenario is cooling down (someone just triggered one), continuing")
    elif status != 200:
        fail(f"/api/chaos returned {status}: {chaos}")
    else:
        step(f"chaos scenario started: {chaos['label']}")

    stats: dict = {}
    for _ in range(60):
        time.sleep(2)
        status, stats = call("/api/stats")
        if status == 200 and stats.get("total", 0) >= 4 and stats.get("auto_resolved", 0) >= 1 \
                and stats.get("pending_review", 0) + stats.get("human_resolved", 0) >= 1:
            break
    else:
        fail(f"cases did not appear in time; last stats: {stats}")
    step(f"{stats['total']} cases triaged, {stats['auto_resolved']} resolved by the agent, "
         f"{stats['pending_review']} waiting for a human (auto rate {stats['auto_rate']:.0%})")

    status, cases = call("/api/cases?limit=20")
    if status != 200 or not cases.get("items"):
        fail("/api/cases returned no cases")
    status, detail = call(f"/api/cases/{cases['items'][0]['id']}")
    if status != 200 or not detail.get("trace") or not detail.get("audit"):
        fail("case detail has no trace or audit entries")
    step(f"case {detail['id']} has a {len(detail['trace'])}-step trace and {len(detail['audit'])} audit entries")

    status, pending = call("/api/cases?status=pending_review&limit=5")
    if status == 200 and pending.get("items") and system.get("dashboard_review"):
        target = pending["items"][0]["id"]
        status, reviewed = call(f"/api/cases/{target}/review",
                                {"decision": "dismiss", "reviewer": "smoke-test", "note": "automated check"})
        if status == 409:
            step(f"case {target} was decided by someone else first (fine)")
        elif status != 200 or reviewed.get("status") != "human_resolved":
            fail(f"review returned {status}: {reviewed}")
        else:
            status, memory = call("/api/memory")
            if status != 200 or not memory.get("items"):
                fail("the human decision was not written to memory")
            step(f"human decision applied to {target} and stored in memory ({len(memory['items'])} remembered)")
    else:
        step("no pending case to review right now (skipped the human-in-the-loop step)")

    status, verdict = call("/api/audit/verify")
    if status != 200 or not verdict.get("valid"):
        fail(f"audit chain verification failed: {verdict}")
    step(f"audit hash chain intact over {verdict['checked']} entries")

    status, searched = call("/api/audit?q=CHAOS_TRIGGERED&limit=5")
    if status != 200:
        fail(f"/api/audit search returned {status}")
    step(f"audit search works ({searched['total']} chaos entries)")

    try:
        import asyncio

        import websockets

        async def check_socket() -> str:
            url = BASE.replace("http", "ws", 1) + "/ws"
            async with websockets.connect(url, open_timeout=10) as socket:
                frame = json.loads(await asyncio.wait_for(socket.recv(), timeout=10))
                return str(frame.get("type"))

        if asyncio.run(check_socket()) != "snapshot":
            fail("the WebSocket did not send a snapshot frame")
        step("WebSocket /ws delivers the live snapshot")
    except ImportError:
        step("WebSocket check skipped (the 'websockets' package is not installed here)")

    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
