"""Signal sources: Roll Call Factbase (Trump archive), news RSS, X API.

All are best-effort: a failed or unconfigured source logs a warning and
returns nothing, so the bot degrades to the diversified baseline instead of
crashing.
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from bot.signals import RawPost

log = logging.getLogger(__name__)

X_API = "https://api.twitter.com/2"


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(text))).strip()


def _parse_when(value) -> datetime | None:
    if isinstance(value, (int, float)) and value > 1e9:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if not isinstance(value, str):
        return None
    for parser in (
        lambda v: datetime.fromisoformat(v.replace("Z", "+00:00")),
        parsedate_to_datetime,
    ):
        try:
            ts = parser(value)
            return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


class RollCallSource:
    """Donald Trump's posts via Roll Call Factbase (rollcall.com/factbase).

    Factbase is Roll Call's archive of Trump's tweets and Truth Social posts.
    There is no documented public JSON API, so this source requests the
    configured archive pages/endpoints and extracts post-shaped records
    generically: any JSON object (top-level or embedded in a script tag)
    carrying a text-like field plus a parseable timestamp field. That keeps
    the integration working across markup changes, and ``base_url`` can be
    pointed at any mirror archive with the same shape without code changes.
    """

    TEXT_KEYS = ("text", "content", "body", "post_text", "message", "transcript")
    DATE_KEYS = ("created_at", "date", "posted_at", "timestamp", "published", "post_date")
    MIN_TEXT_LEN = 25

    def __init__(self, figures: tuple[str, ...] = ("donald-trump",),
                 base_url: str = "https://rollcall.com/factbase",
                 session: requests.Session | None = None):
        self.figures = figures
        self.base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._session.headers.setdefault("User-Agent", "geo-trading-bot/0.1")

    def fetch(self, limit_per_figure: int = 50) -> list[RawPost]:
        posts: list[RawPost] = []
        for figure in self.figures:
            url = f"{self.base_url}/{figure}/topic/social/"
            try:
                resp = self._session.get(url, timeout=20,
                                         headers={"Accept": "application/json, text/html"})
                resp.raise_for_status()
                found = self.extract_posts(resp.text, figure)[:limit_per_figure]
                log.info("rollcall: %d posts for %s", len(found), figure)
                posts.extend(found)
            except requests.RequestException as e:
                log.warning("rollcall fetch failed for %s: %s", figure, e)
        return posts

    @classmethod
    def extract_posts(cls, payload: str, figure: str) -> list[RawPost]:
        """Pull post records out of raw JSON or JSON embedded in HTML."""
        candidates: list = []
        try:
            candidates.append(json.loads(payload))
        except ValueError:
            for match in re.finditer(
                r"<script[^>]*type=[\"']application/(?:ld\+)?json[\"'][^>]*>(.*?)</script>",
                payload, re.DOTALL,
            ):
                try:
                    candidates.append(json.loads(match.group(1)))
                except ValueError:
                    continue

        posts, seen = [], set()
        for candidate in candidates:
            for record in cls._walk(candidate):
                post = cls._record_to_post(record, figure)
                if post and post.text[:120] not in seen:
                    seen.add(post.text[:120])
                    posts.append(post)
        posts.sort(key=lambda p: p.timestamp, reverse=True)
        return posts

    @staticmethod
    def _walk(obj):
        if isinstance(obj, dict):
            yield obj
            for v in obj.values():
                yield from RollCallSource._walk(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from RollCallSource._walk(v)

    @classmethod
    def _record_to_post(cls, record: dict, figure: str) -> RawPost | None:
        text = next(
            (record[k] for k in cls.TEXT_KEYS
             if isinstance(record.get(k), str) and len(record[k]) >= cls.MIN_TEXT_LEN),
            None,
        )
        when = next(
            (ts for k in cls.DATE_KEYS if (ts := _parse_when(record.get(k)))), None
        )
        if not text or not when:
            return None
        return RawPost(
            text=_strip_html(text)[:1000],
            source=f"rollcall:{figure}",
            timestamp=when,
            url=str(record.get("url", "")),
        )


class XSource:
    """Polls recent posts from the configured accounts via the X API v2."""

    def __init__(self, bearer_token: str, accounts: tuple[str, ...]):
        self.accounts = accounts
        self._session = requests.Session()
        self._session.headers["Authorization"] = f"Bearer {bearer_token}"
        self._user_ids: dict[str, str] = {}

    def _resolve_user_ids(self) -> None:
        missing = [a for a in self.accounts if a not in self._user_ids]
        if not missing:
            return
        resp = self._session.get(
            f"{X_API}/users/by", params={"usernames": ",".join(missing)}, timeout=15
        )
        resp.raise_for_status()
        for user in resp.json().get("data", []):
            self._user_ids[user["username"]] = user["id"]

    def fetch(self, max_per_account: int = 10) -> list[RawPost]:
        posts: list[RawPost] = []
        try:
            self._resolve_user_ids()
        except requests.RequestException as e:
            log.warning("X API user lookup failed: %s", e)
            return posts
        for account, user_id in self._user_ids.items():
            try:
                resp = self._session.get(
                    f"{X_API}/users/{user_id}/tweets",
                    params={
                        "max_results": max_per_account,
                        "tweet.fields": "created_at",
                        "exclude": "retweets,replies",
                    },
                    timeout=15,
                )
                resp.raise_for_status()
                for tweet in resp.json().get("data", []):
                    posts.append(
                        RawPost(
                            text=tweet["text"],
                            source=account,
                            timestamp=datetime.fromisoformat(
                                tweet["created_at"].replace("Z", "+00:00")
                            ),
                            url=f"https://x.com/{account}/status/{tweet['id']}",
                        )
                    )
            except requests.RequestException as e:
                log.warning("X API fetch failed for @%s: %s", account, e)
        return posts


class RssSource:
    """Polls news headlines from RSS feeds (feedparser if present, stdlib fallback)."""

    def __init__(self, feeds: tuple[str, ...]):
        self.feeds = feeds

    def fetch(self, max_per_feed: int = 25) -> list[RawPost]:
        posts: list[RawPost] = []
        for feed in self.feeds:
            try:
                posts.extend(self._fetch_feed(feed, max_per_feed))
            except Exception as e:
                log.warning("RSS fetch failed for %s: %s", feed, e)
        return posts

    def _fetch_feed(self, url: str, limit: int) -> list[RawPost]:
        resp = requests.get(url, timeout=15, headers={"User-Agent": "geo-trading-bot/0.1"})
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        items = root.iter("item")
        posts = []
        for item in list(items)[:limit]:
            title = (item.findtext("title") or "").strip()
            desc = (item.findtext("description") or "").strip()
            if not title:
                continue
            pub = item.findtext("pubDate")
            try:
                ts = parsedate_to_datetime(pub) if pub else datetime.now(timezone.utc)
            except (TypeError, ValueError):
                ts = datetime.now(timezone.utc)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            posts.append(
                RawPost(
                    text=f"{title}. {desc}"[:500],
                    source=url,
                    timestamp=ts,
                    url=item.findtext("link") or "",
                )
            )
        return posts


def gather_posts(
    x_bearer_token: str | None,
    x_accounts: tuple[str, ...],
    rss_feeds: tuple[str, ...],
    rollcall_figures: tuple[str, ...] = (),
    rollcall_base_url: str = "https://rollcall.com/factbase",
) -> list[RawPost]:
    posts: list[RawPost] = []
    if rollcall_figures:
        posts.extend(RollCallSource(rollcall_figures, rollcall_base_url).fetch())
    if x_bearer_token and x_accounts:
        posts.extend(XSource(x_bearer_token, x_accounts).fetch())
    elif x_accounts:
        log.info("X_BEARER_TOKEN not set — skipping X accounts")
    if rss_feeds:
        posts.extend(RssSource(rss_feeds).fetch())
    return posts
