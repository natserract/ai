"""Slack Web API: read allowlisted channels for relevant threads; send approved questions."""
from __future__ import annotations

import os
import time

import httpx

from ..context.retrieval import BM25
from ..util import ReviewLoopError
from .base import SourceDoc


class SlackError(ReviewLoopError):
    pass


class SlackClient:
    def __init__(self, token: str | None = None):
        self.token = token or os.environ.get("SLACK_TOKEN") or os.environ.get("SLACK_BOT_TOKEN")
        self.client = httpx.Client(timeout=30, base_url="https://slack.com/api/")

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _call(self, method: str, http: str = "GET", **params) -> dict:
        headers = {"Authorization": f"Bearer {self.token}"}
        if http == "GET":
            r = self.client.get(method, params=params, headers=headers)
        else:
            r = self.client.post(method, json=params, headers=headers)
        data = r.json()
        if not data.get("ok"):
            raise SlackError(f"Slack {method}: {data.get('error')}")
        return data

    def channel_ids(self, names: list[str]) -> dict[str, str]:
        wanted = {n.lstrip("#") for n in names}
        found: dict[str, str] = {}
        cursor = None
        while True:
            data = self._call("conversations.list", limit=200, cursor=cursor or "", types="public_channel,private_channel")
            for c in data.get("channels", []):
                if c["name"] in wanted or c["id"] in wanted:
                    found[c["name"]] = c["id"]
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor or len(found) == len(wanted):
                return found

    def history(self, channel_id: str, oldest: float, limit: int = 200) -> list[dict]:
        data = self._call("conversations.history", channel=channel_id, oldest=str(oldest), limit=min(limit, 200))
        return data.get("messages", [])

    def replies(self, channel_id: str, ts: str) -> list[dict]:
        return self._call("conversations.replies", channel=channel_id, ts=ts, limit=100).get("messages", [])

    def permalink(self, channel_id: str, ts: str) -> str:
        try:
            return self._call("chat.getPermalink", channel=channel_id, message_ts=ts).get("permalink", "")
        except SlackError:
            return ""

    def post(self, channel: str, text: str) -> dict:
        return self._call("chat.postMessage", http="POST", channel=channel, text=text)

    def dm(self, user_id: str, text: str) -> dict:
        ch = self._call("conversations.open", http="POST", users=user_id)["channel"]["id"]
        return self.post(ch, text)


def gather_slack(ws, query: str, k: int = 6) -> list[SourceDoc]:
    cfg = ws.get("sources.slack", {})
    if not cfg.get("enabled") or not cfg.get("channels"):
        return []
    sc = SlackClient()
    if not sc.enabled:
        return []
    oldest = time.time() - 86400 * int(cfg.get("lookback_days", 30))
    index = BM25()
    msgs: dict[str, tuple[str, dict]] = {}
    try:
        ids = sc.channel_ids(cfg["channels"])
    except SlackError:
        return []
    for name, cid in ids.items():
        try:
            for m in sc.history(cid, oldest, int(cfg.get("max_messages", 200))):
                if m.get("subtype"):
                    continue
                key = f"{cid}:{m['ts']}"
                msgs[key] = (name, m)
                index.add(key, m.get("text", ""))
        except SlackError:
            continue
    out = []
    for doc, _score in index.search(query, k=k):
        name, m = msgs[doc.id]
        cid, ts = doc.id.split(":", 1)
        text = m.get("text", "")
        if m.get("reply_count"):
            try:
                text = "\n".join(f"{r.get('user', '?')}: {r.get('text', '')}" for r in sc.replies(cid, ts))
            except SlackError:
                pass
        out.append(SourceDoc("slack", f"slack:{name}:{ts}", f"Slack #{name}", text, sc.permalink(cid, ts),
                             m.get("user", "")))
    return out
