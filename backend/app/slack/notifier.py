"""Slack integration (Bolt for Python).

Two pieces:
  * SlackNotifier       posts the interactive escalation message and later
                        replaces its buttons with the outcome (needs the bot token).
  * build_slack_handler Bolt app that receives button clicks on POST /slack/events,
                        verifies Slack's signature, and calls back into the agent
                        (needs the bot token and the signing secret).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Awaitable, Callable

from app.slack.blocks import escalation_blocks, resolved_blocks

log = logging.getLogger("tradeguard.slack")

ResolveFn = Callable[[str, str, str, str], Awaitable[dict]]


class SlackNotifier:
    def __init__(self, settings: Any) -> None:
        from slack_sdk.web.async_client import AsyncWebClient  # lazy: optional dependency for the core

        self._client = AsyncWebClient(token=settings.slack_bot_token)
        self._channel = settings.slack_channel_id
        self._dashboard = settings.dashboard_url

    async def post_escalation(self, case: dict) -> dict | None:
        text, blocks = escalation_blocks(case, self._dashboard)
        response = await self._client.chat_postMessage(
            channel=self._channel, text=text, blocks=blocks, unfurl_links=False, unfurl_media=False
        )
        return {"channel": response["channel"], "ts": response["ts"]}

    async def mark_resolved(self, case: dict, reviewer: str) -> None:
        if not case.get("slack_ts") or not case.get("slack_channel"):
            return
        text, blocks = resolved_blocks(case, reviewer, self._dashboard)
        await self._client.chat_update(channel=case["slack_channel"], ts=case["slack_ts"], text=text, blocks=blocks)


def build_slack_handler(settings: Any, resolve: ResolveFn) -> Any:
    """Return a FastAPI-compatible request handler for Slack interactivity."""
    from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
    from slack_bolt.async_app import AsyncApp

    bolt = AsyncApp(token=settings.slack_bot_token, signing_secret=settings.slack_signing_secret)

    @bolt.action(re.compile(r"^tg_(approve|freeze|dismiss)$"))
    async def on_decision(ack: Any, body: dict, action: dict, respond: Any) -> None:
        await ack()  # Slack needs an answer within 3 seconds; do the work afterwards
        decision = str(action["action_id"]).removeprefix("tg_")
        case_id = str(action.get("value", ""))
        user = body.get("user") or {}
        user_id = user.get("id", "unknown")
        user_name = user.get("username") or user.get("name") or user_id
        try:
            await resolve(case_id, decision, f"slack:{user_id}", f"@{user_name}")
        except Exception as exc:
            message = getattr(exc, "message", None) or f"Could not apply the decision: {exc}"
            log.warning("slack decision on %s failed: %s", case_id, message)
            try:
                await respond(text=f":warning: {message}", response_type="ephemeral", replace_original=False)
            except Exception:
                log.exception("could not send the ephemeral Slack reply")

    @bolt.error
    async def on_error(error: Exception) -> None:
        log.error("slack bolt error: %s", error)

    return AsyncSlackRequestHandler(bolt)
