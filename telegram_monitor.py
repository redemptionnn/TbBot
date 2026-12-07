"""Official bot-based Discord -> Telegram alert & command monitor for TrustBridge."""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any

import aiohttp
import discord

import db

TELEGRAM_SEND_URL = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_UPDATES_URL = "https://api.telegram.org/bot{token}/getUpdates"
INVITE_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord\.com/invite|discordapp\.com/invite)/[A-Za-z0-9-]+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MonitorConfig:
    guild_id: int
    category_ids: frozenset[int]
    role_ids: frozenset[int]
    main_user_id: int
    ticket_category_ids: frozenset[int]
    ticket_prefixes: tuple[str, ...]
    ticket_require_prefix: bool
    keyword_alert_words: tuple[str, ...]
    self_promo_action: str
    self_promo_scan_all_channels: bool
    self_promo_exempt_channel_ids: frozenset[int]
    self_promo_phrases: tuple[str, ...]
    daily_summary_enabled: bool
    daily_summary_time: dt_time
    ignore_bot_members: bool
    ignore_bots: bool
    telegram_chat_id: str


def _parse_time_hhmm(value: str, fallback: dt_time = dt_time(23, 59)) -> dt_time:
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(value or "").strip())
    if not m:
        return fallback
    return dt_time(hour=int(m.group(1)), minute=int(m.group(2)))


def load_monitor_config(path: Path) -> MonitorConfig | None:
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or str(raw.get("telegram_chat_id") or "")).strip()
    if not chat_id:
        return None
    action = str(raw.get("self_promo_action") or "log").strip().casefold()
    if action not in {"log", "delete"}:
        action = "log"
    return MonitorConfig(
        guild_id=int(raw["guild_id"]),
        category_ids=frozenset(int(x) for x in raw.get("category_ids", [])),
        role_ids=frozenset(int(x) for x in raw.get("role_ids", [])),
        main_user_id=int(raw["main_user_id"]),
        ticket_category_ids=frozenset(int(x) for x in raw.get("ticket_category_ids", [])),
        ticket_prefixes=tuple(str(x).casefold() for x in raw.get("ticket_name_prefixes", ["ticket-", "ticket_"])),
        ticket_require_prefix=bool(raw.get("ticket_require_prefix", True)),
        keyword_alert_words=tuple(str(x).strip().casefold() for x in raw.get("keyword_alert_words", []) if str(x).strip()),
        self_promo_action=action,
        self_promo_scan_all_channels=bool(raw.get("self_promo_scan_all_channels", True)),
        self_promo_exempt_channel_ids=frozenset(int(x) for x in raw.get("self_promo_exempt_channel_ids", [])),
        self_promo_phrases=tuple(str(x).strip().casefold() for x in raw.get("self_promo_phrases", []) if str(x).strip()),
        daily_summary_enabled=bool(raw.get("daily_summary_enabled", True)),
        daily_summary_time=_parse_time_hhmm(raw.get("daily_summary_time", "23:59")),
        ignore_bot_members=bool(raw.get("ignore_bot_members", True)),
        ignore_bots=bool(raw.get("ignore_bots", True)),
        telegram_chat_id=chat_id,
    )


def _time_text(dt: datetime | None) -> str:
    if dt is None:
        return "unknown"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone()
    utc_dt = dt.astimezone(timezone.utc)
    return f"{local_dt.strftime('%Y-%m-%d %H:%M:%S %Z')} ({utc_dt.strftime('%H:%M:%S UTC')})"


def _category_and_channel(channel: Any) -> tuple[int | None, str, str]:
    if isinstance(channel, discord.Thread):
        parent = channel.parent
        cat = getattr(parent, "category", None) if parent else None
        ch_name = f"{parent.name} / {channel.name}" if parent else channel.name
        return (cat.id if cat else None), (cat.name if cat else "No category"), ch_name
    cat = getattr(channel, "category", None)
    return (cat.id if cat else None), (cat.name if cat else "No category"), getattr(channel, "name", "unknown")


def _parse_duration(value: str) -> timedelta | None:
    m = re.fullmatch(r"(\d+)([smhd])", value.strip().casefold())
    if not m:
        return None
    amount = int(m.group(1))
    unit = m.group(2)
    delta = {
        "s": timedelta(seconds=amount),
        "m": timedelta(minutes=amount),
        "h": timedelta(hours=amount),
        "d": timedelta(days=amount),
    }[unit]
    if delta < timedelta(minutes=1) or delta > timedelta(days=30):
        return None
    return delta


def _parse_quiet(value: str) -> tuple[dt_time, dt_time] | None:
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)", value.strip())
    if not m:
        return None
    return dt_time(int(m.group(1)), int(m.group(2))), dt_time(int(m.group(3)), int(m.group(4)))


class MonitorStore:
    """SQLite-backed state, availability, and daily summary stats inside db.DB_PATH."""

    def get_kv(self, key: str, default: str | None = None) -> str | None:
        with db.get_conn() as conn:
            row = conn.execute("SELECT value FROM monitor_kv WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row and row["value"] is not None else default

    def set_kv(self, key: str, value: str | None) -> None:
        with db.get_conn() as conn:
            if value is None:
                conn.execute("DELETE FROM monitor_kv WHERE key = ?", (key,))
            else:
                conn.execute(
                    """
                    INSERT INTO monitor_kv (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, value),
                )

    def set_available(self, user_id: int, name: str, available: bool) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO monitor_staff (user_id, name, available, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name = excluded.name,
                    available = excluded.available,
                    updated_at = excluded.updated_at
                """,
                (user_id, name, 1 if available else 0, now_iso),
            )

    def availability_summary(self) -> str:
        with db.get_conn() as conn:
            rows = conn.execute("SELECT name FROM monitor_staff WHERE available = 1 ORDER BY updated_at ASC").fetchall()
        names = [str(r["name"]) for r in rows]
        oncall = self.get_kv("oncall_name")
        parts = [f"Available: {', '.join(names) if names else 'none'}"]
        if oncall:
            parts.append(f"on-call: {oncall}")
        return "; ".join(parts)

    def is_suppressed(self, now: datetime | None = None) -> tuple[bool, str]:
        now = now or datetime.now().astimezone()
        pause_raw = self.get_kv("pause_until")
        if pause_raw:
            try:
                until = datetime.fromisoformat(pause_raw)
                if until > now:
                    return True, f"paused until {until.strftime('%Y-%m-%d %H:%M')}"
                self.set_kv("pause_until", None)
            except ValueError:
                self.set_kv("pause_until", None)

        q_start = self.get_kv("quiet_start")
        q_end = self.get_kv("quiet_end")
        if q_start and q_end:
            parsed = _parse_quiet(f"{q_start}-{q_end}")
            if parsed:
                start_t, end_t = parsed
                cur_t = now.time().replace(tzinfo=None)
                in_window = (
                    (start_t <= cur_t < end_t)
                    if start_t < end_t
                    else (cur_t >= start_t or cur_t < end_t)
                )
                if in_window:
                    return True, f"quiet hours ({q_start}-{q_end})"
        return False, "active"

    def record_event(
        self,
        *,
        event_type: str,
        tags: str,
        category_id: int | None,
        category_name: str,
        channel_id: int | None,
        channel_name: str,
        user_id: int | None,
        user_name: str,
        content: str,
        link: str,
        suppressed: bool,
        occurred_at: datetime | None = None,
    ) -> None:
        dt = occurred_at or datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts_utc = dt.astimezone(timezone.utc).isoformat()
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO monitor_events (
                    ts_utc, event_type, tags, category_id, category_name,
                    channel_id, channel_name, user_id, user_name, content, link, suppressed
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts_utc,
                    event_type,
                    tags,
                    category_id,
                    category_name,
                    channel_id,
                    channel_name,
                    user_id,
                    user_name,
                    content[:1500],
                    link,
                    1 if suppressed else 0,
                ),
            )

    def daily_stats(self, day: date | None = None) -> dict[str, int]:
        day = day or datetime.now().astimezone().date()
        local_tz = datetime.now().astimezone().tzinfo
        start_utc = datetime.combine(day, dt_time.min, tzinfo=local_tz).astimezone(timezone.utc).isoformat()
        end_utc = datetime.combine(day + timedelta(days=1), dt_time.min, tzinfo=local_tz).astimezone(timezone.utc).isoformat()
        counts = {
            "role_pings": 0,
            "direct_pings": 0,
            "keyword_alerts": 0,
            "self_promo": 0,
            "tickets": 0,
            "joins": 0,
            "leaves": 0,
            "suppressed": 0,
            "total": 0,
        }
        with db.get_conn() as conn:
            rows = conn.execute(
                "SELECT event_type, tags, suppressed FROM monitor_events WHERE ts_utc >= ? AND ts_utc < ?",
                (start_utc, end_utc),
            ).fetchall()
        for row in rows:
            counts["total"] += 1
            if row["suppressed"]:
                counts["suppressed"] += 1
            tags = {t for t in str(row["tags"] or "").split(",") if t}
            etype = str(row["event_type"] or "")
            if "role_mention" in tags:
                counts["role_pings"] += 1
            if "direct_mention" in tags:
                counts["direct_pings"] += 1
            if "keyword" in tags:
                counts["keyword_alerts"] += 1
            if etype == "self_promo":
                counts["self_promo"] += 1
            elif etype == "ticket":
                counts["tickets"] += 1
            elif etype == "member_join":
                counts["joins"] += 1
            elif etype == "member_leave":
                counts["leaves"] += 1
        return counts


class TelegramMonitor:
    """Runs Telegram alert queue, Telegram command polling, and daily summary loop inside TbBot."""

    def __init__(self, bot: discord.Client, config: MonitorConfig, tg_token: str) -> None:
        self.bot = bot
        self.config = config
        self._token = tg_token
        self.store = MonitorStore()
        self._session: aiohttp.ClientSession | None = None
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._seen_keys: set[str] = set()
        self._seen_order: list[str] = []
        self._tasks: list[asyncio.Task[Any]] = []
        self._offset: int | None = None

        words = [re.escape(w) for w in config.keyword_alert_words]
        self._kw_re = re.compile(rf"\b(?:{'|'.join(words)})\b", re.IGNORECASE) if words else None
        phrases = [re.escape(p) for p in config.self_promo_phrases]
        self._promo_re = re.compile(rf"\b(?:{'|'.join(phrases)})\b", re.IGNORECASE) if phrases else None

    @classmethod
    def from_env(cls, bot: discord.Client, base_dir: Path) -> TelegramMonitor | None:
        tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        if not tg_token:
            return None
        cfg = load_monitor_config(base_dir / "monitor_config.json")
        if not cfg:
            print("⚠️ TELEGRAM_BOT_TOKEN is set, but monitor_config.json or telegram_chat_id is missing.")
            return None
        return cls(bot, cfg, tg_token)

    async def start(self) -> None:
        if self._session is not None:
            return
        self._session = aiohttp.ClientSession()
        self._tasks = [
            asyncio.create_task(self._dispatch_loop(), name="tg-alert-dispatcher"),
            asyncio.create_task(self._poll_commands_loop(), name="tg-command-poller"),
        ]
        if self.config.daily_summary_enabled:
            self._tasks.append(asyncio.create_task(self._daily_summary_loop(), name="tg-daily-summary"))
        print(f"✅ Telegram Monitor active for guild {self.config.guild_id} -> chat {self.config.telegram_chat_id}")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def send_direct(self, text: str) -> None:
        if not self._session:
            return
        if len(text) > 4000:
            text = text[:3999].rstrip() + "…"
        payload = {
            "chat_id": self.config.telegram_chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        url = TELEGRAM_SEND_URL.format(token=self._token)
        try:
            async with self._session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200 or not isinstance(data, dict) or not data.get("ok"):
                    desc = data.get("description", "no details") if isinstance(data, dict) else "invalid JSON"
                    raise RuntimeError(f"Telegram HTTP {resp.status}: {desc}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            safe_msg = str(exc).replace(self._token, "<telegram-token>")
            raise RuntimeError(f"Telegram send failed: {safe_msg}") from None

    async def emit(
        self,
        dedupe_key: str,
        text: str,
        *,
        event_type: str,
        tags: str,
        category_id: int | None = None,
        category_name: str = "No category",
        channel_id: int | None = None,
        channel_name: str = "",
        user_id: int | None = None,
        user_name: str = "",
        content: str = "",
        link: str = "",
        occurred_at: datetime | None = None,
    ) -> bool:
        if dedupe_key in self._seen_keys:
            return False
        self._seen_keys.add(dedupe_key)
        self._seen_order.append(dedupe_key)
        if len(self._seen_order) > 5000:
            oldest = self._seen_order.pop(0)
            self._seen_keys.discard(oldest)

        suppressed, _ = self.store.is_suppressed()
        self.store.record_event(
            event_type=event_type,
            tags=tags,
            category_id=category_id,
            category_name=category_name,
            channel_id=channel_id,
            channel_name=channel_name,
            user_id=user_id,
            user_name=user_name,
            content=content,
            link=link,
            suppressed=suppressed,
            occurred_at=occurred_at,
        )
        if not suppressed:
            await self._queue.put(text)
        return not suppressed

    async def _dispatch_loop(self) -> None:
        while True:
            text = await self._queue.get()
            try:
                for attempt in range(3):
                    try:
                        await self.send_direct(text)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if attempt == 2:
                            print(f"⚠️ Telegram delivery failed: {exc}")
                        else:
                            await asyncio.sleep(2**attempt)
            finally:
                self._queue.task_done()
            await asyncio.sleep(0.35)

    def _self_promo_hits(self, content: str) -> list[str]:
        if not content:
            return []
        hits: list[str] = []
        if INVITE_RE.search(content):
            hits.append("discord_invite")
        if self._promo_re:
            for m in self._promo_re.finditer(content):
                phrase = m.group(0).casefold()
                if phrase not in hits:
                    hits.append(phrase)
        return hits

    def _keyword_hits(self, content: str) -> list[str]:
        if not content or not self._kw_re:
            return []
        hits: list[str] = []
        for m in self._kw_re.finditer(content):
            word = m.group(0).casefold()
            if word not in hits:
                hits.append(word)
        return hits

    async def handle_message(self, message: discord.Message) -> None:
        if not message.guild or message.guild.id != self.config.guild_id:
            return
        if self.bot.user and message.author.id == self.bot.user.id:
            return
        if self.config.ignore_bots and message.author.bot:
            return

        category_id, category_name, channel_name = _category_and_channel(message.channel)
        content = message.content or ""

        promo_hits = self._self_promo_hits(content)
        if promo_hits and message.channel.id not in self.config.self_promo_exempt_channel_ids:
            is_staff = False
            if isinstance(message.author, discord.Member):
                perms = message.channel.permissions_for(message.author)
                is_staff = perms.administrator or perms.manage_messages or perms.manage_guild
            if not is_staff and (self.config.self_promo_scan_all_channels or category_id in self.config.category_ids):
                action_label = "logged only"
                delete_error = ""
                if self.config.self_promo_action == "delete":
                    try:
                        await message.delete()
                        action_label = "deleted"
                    except Exception as exc:
                        delete_error = f"{type(exc).__name__}: {exc}"
                        action_label = f"delete failed ({delete_error})"

                lines = [
                    "<b>🚫 SELF-PROMO DETECTED</b>",
                    f"<b>Server:</b> {html.escape(message.guild.name)}",
                    f"<b>Category:</b> {html.escape(category_name)}",
                    f"<b>Channel:</b> {html.escape(channel_name)} ({html.escape(message.channel.mention)})",
                    f"<b>Time:</b> {html.escape(_time_text(message.created_at))}",
                    f"<b>Author:</b> {html.escape(message.author.display_name)} (@{html.escape(message.author.name)} / {message.author.id})",
                    f"<b>Matched:</b> {html.escape(', '.join(promo_hits))}",
                    f"<b>Action:</b> {html.escape(action_label)}",
                    f"<b>Link:</b> {html.escape(message.jump_url)}",
                    "<b>Message:</b>",
                    f"<pre>{html.escape(content or '[no text content]')}</pre>",
                ]
                await self.emit(
                    f"promo:{message.id}",
                    "\n".join(lines),
                    event_type="self_promo",
                    tags="self_promo",
                    category_id=category_id,
                    category_name=category_name,
                    channel_id=message.channel.id,
                    channel_name=channel_name,
                    user_id=message.author.id,
                    user_name=str(message.author),
                    content=content,
                    link=message.jump_url,
                    occurred_at=message.created_at,
                )
                return

        if category_id not in self.config.category_ids:
            return

        role_hits = [r for r in message.role_mentions if r.id in self.config.role_ids]
        main_hit = any(u.id == self.config.main_user_id for u in message.mentions) or (
            f"<@{self.config.main_user_id}>" in content or f"<@!{self.config.main_user_id}>" in content
        )
        keyword_hits = self._keyword_hits(content)
        if not role_hits and not main_hit and not keyword_hits:
            return

        tags: list[str] = []
        if role_hits:
            tags.append("role_mention")
        if main_hit:
            tags.append("direct_mention")
        if keyword_hits:
            tags.append("keyword")

        has_mention = bool(role_hits or main_hit)
        if keyword_hits and has_mention:
            title = "🚨 MENTION + KEYWORD"
        elif keyword_hits:
            title = "🚨 KEYWORD ALERT"
        elif role_hits and main_hit:
            title = "🚨 ROLE + DIRECT MENTION"
        elif main_hit:
            title = "🚨 DIRECT MENTION"
        else:
            title = "🚨 ROLE MENTION"

        pinged_parts: list[str] = []
        if role_hits:
            pinged_parts.append(", ".join(f"@{r.name}" for r in role_hits))
        if main_hit:
            pinged_parts.append("your main account")

        lines = [
            f"<b>{title}</b>",
            f"<b>Server:</b> {html.escape(message.guild.name)}",
            f"<b>Category:</b> {html.escape(category_name)}",
            f"<b>Channel:</b> {html.escape(channel_name)} ({html.escape(message.channel.mention)})",
            f"<b>Time:</b> {html.escape(_time_text(message.created_at))}",
            f"<b>Author:</b> {html.escape(message.author.display_name)} (@{html.escape(message.author.name)} / {message.author.id})",
        ]
        if pinged_parts:
            lines.append(f"<b>Pinged:</b> {html.escape(' + '.join(pinged_parts))}")
        if keyword_hits:
            lines.append(f"<b>Keywords:</b> {html.escape(', '.join(keyword_hits))}")
        lines.extend(
            [
                f"<b>Link:</b> {html.escape(message.jump_url)}",
                "<b>Message:</b>",
                f"<pre>{html.escape(content or '[no text content]')}</pre>",
            ]
        )
        if message.attachments:
            lines.append("<b>Attachments:</b>")
            lines.extend(f"• {html.escape(a.filename)}: {html.escape(a.url)}" for a in message.attachments[:5])

        await self.emit(
            f"message:{message.id}",
            "\n".join(lines),
            event_type="message",
            tags=",".join(tags),
            category_id=category_id,
            category_name=category_name,
            channel_id=message.channel.id,
            channel_name=channel_name,
            user_id=message.author.id,
            user_name=str(message.author),
            content=content,
            link=message.jump_url,
            occurred_at=message.created_at,
        )

    async def handle_ticket_channel(self, channel: Any) -> None:
        if not getattr(channel, "guild", None) or channel.guild.id != self.config.guild_id:
            return
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return

        category_id, category_name, channel_name = _category_and_channel(channel)
        if category_id not in self.config.ticket_category_ids:
            return
        if self.config.ticket_require_prefix and not any(channel.name.casefold().startswith(p) for p in self.config.ticket_prefixes):
            return

        opener = None
        guild_me = channel.guild.me
        candidates: list[discord.Member] = []
        for target, overwrite in getattr(channel, "overwrites", {}).items():
            if isinstance(target, discord.Member) and not target.bot and (guild_me is None or target.id != guild_me.id):
                if overwrite.view_channel is True or overwrite.read_messages is True:
                    candidates.append(target)
        if len(candidates) == 1:
            opener = candidates[0]

        topic = getattr(channel, "topic", None) or "No ticket topic."
        link = f"https://discord.com/channels/{channel.guild.id}/{channel.id}"
        lines = [
            "<b>🎫 NEW TICKET</b>",
            f"<b>Server:</b> {html.escape(channel.guild.name)}",
            f"<b>Category:</b> {html.escape(category_name)}",
            f"<b>Channel:</b> {html.escape(channel_name)} ({html.escape(channel.mention)})",
            f"<b>Created:</b> {html.escape(_time_text(channel.created_at))}",
            (
                f"<b>Opener:</b> {html.escape(opener.display_name)} (@{html.escape(opener.name)} / {opener.id})"
                if opener
                else "<b>Opener:</b> could not be inferred"
            ),
            f"<b>Topic:</b> {html.escape(topic)}",
            f"<b>Staff availability:</b> {html.escape(self.store.availability_summary())}",
            f"<b>Link:</b> {link}",
        ]
        await self.emit(
            f"ticket:{channel.id}",
            "\n".join(lines),
            event_type="ticket",
            tags="ticket",
            category_id=category_id,
            category_name=category_name,
            channel_id=channel.id,
            channel_name=channel_name,
            user_id=opener.id if opener else None,
            user_name=str(opener) if opener else "",
            content=topic,
            link=link,
            occurred_at=channel.created_at,
        )

    async def handle_member(self, member: discord.Member, *, joined: bool) -> None:
        if member.guild.id != self.config.guild_id:
            return
        if self.config.ignore_bot_members and member.bot:
            return

        title = "👤 MEMBER JOINED" if joined else "👤 MEMBER LEFT"
        lines = [
            f"<b>{title}</b>",
            f"<b>Server:</b> {html.escape(member.guild.name)}",
            f"<b>Member:</b> {html.escape(member.display_name)} (@{html.escape(member.name)} / {member.id})",
            f"<b>Account created:</b> {html.escape(_time_text(member.created_at))}",
        ]
        if member.joined_at:
            lines.append(f"<b>Joined server:</b> {html.escape(_time_text(member.joined_at))}")
        m_count = member.guild.member_count if member.guild.member_count is not None else "?"
        lines.append(f"<b>Member count:</b> {m_count}")
        if member.bot:
            lines.append("<b>Note:</b> this member is a bot")

        etype = "member_join" if joined else "member_leave"
        now_dt = datetime.now(timezone.utc)
        await self.emit(
            f"{etype}:{member.id}:{int(now_dt.timestamp()) // 5}",
            "\n".join(lines),
            event_type=etype,
            tags=etype,
            user_id=member.id,
            user_name=str(member),
            occurred_at=now_dt,
        )

    def format_summary_text(self, day: date | None = None) -> str:
        target_day = day or datetime.now().astimezone().date()
        stats = self.store.daily_stats(target_day)
        return "\n".join(
            [
                f"<b>📊 Daily summary — {target_day.isoformat()}</b>",
                f"<b>Role pings:</b> {stats['role_pings']}",
                f"<b>Direct pings:</b> {stats['direct_pings']}",
                f"<b>Keyword alerts:</b> {stats['keyword_alerts']}",
                f"<b>Self-promo attempts:</b> {stats['self_promo']}",
                f"<b>Tickets opened:</b> {stats['tickets']}",
                f"<b>Members joined:</b> {stats['joins']}",
                f"<b>Members left:</b> {stats['leaves']}",
                f"<b>Suppressed by pause/quiet:</b> {stats['suppressed']}",
                f"<b>Total events:</b> {stats['total']}",
            ]
        )

    async def _poll_commands_loop(self) -> None:
        url = TELEGRAM_UPDATES_URL.format(token=self._token)
        while True:
            params: dict[str, Any] = {"timeout": 30, "allowed_updates": json.dumps(["message"])}
            if self._offset is not None:
                params["offset"] = self._offset
            try:
                assert self._session is not None
                async with self._session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=40)) as resp:
                    data = await resp.json(content_type=None)
                    if resp.status == 409:
                        print("⚠️ Telegram commands unavailable: bot has a webhook configured.")
                        return
                    if resp.status != 200 or not isinstance(data, dict):
                        await asyncio.sleep(5)
                        continue
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(5)
                continue

            for update in data.get("result", []):
                self._offset = int(update["update_id"]) + 1
                with contextlib.suppress(Exception):
                    await self._handle_tg_command(update)

    async def _handle_tg_command(self, update: dict[str, Any]) -> None:
        msg = update.get("message")
        if not isinstance(msg, dict):
            return
        chat = msg.get("chat", {})
        if str(chat.get("id")) != self.config.telegram_chat_id:
            return
        text = str(msg.get("text") or "").strip()
        if not text.startswith("/"):
            return

        parts = text.split()
        cmd = parts[0].split("@", 1)[0].casefold()
        args = parts[1:]
        sender = msg.get("from", {}) if isinstance(msg.get("from"), dict) else {}
        sender_id = int(sender.get("id", 0))
        sender_name = str(sender.get("first_name") or sender.get("username") or sender_id)

        if cmd in {"/start", "/help"}:
            await self.send_direct(
                "<b>TrustBridge Telegram Monitor</b>\n"
                "/status — state & today's stats\n"
                "/available — mark yourself available\n"
                "/off — mark yourself unavailable\n"
                "/oncall NAME — set on-call staff\n"
                "/pause [30m|2h|1d] — pause alerts\n"
                "/resume — resume alerts\n"
                "/quiet HH:MM-HH:MM | off — quiet hours\n"
                "/roles — list monitored roles\n"
                "/summary — send today's summary\n"
                "/test — send test alert"
            )
        elif cmd == "/status":
            _, state_desc = self.store.is_suppressed()
            stats = self.store.daily_stats()
            await self.send_direct(
                f"<b>Monitor state:</b> {html.escape(state_desc)}\n"
                f"<b>Staff:</b> {html.escape(self.store.availability_summary())}\n"
                f"<b>Today's events:</b> {stats['total']} (tickets: {stats['tickets']}, role pings: {stats['role_pings']})"
            )
        elif cmd == "/available":
            self.store.set_available(sender_id, sender_name, True)
            await self.send_direct(f"✅ Marked <b>{html.escape(sender_name)}</b> as available.")
        elif cmd == "/off":
            self.store.set_available(sender_id, sender_name, False)
            await self.send_direct(f"Marked <b>{html.escape(sender_name)}</b> unavailable.")
        elif cmd == "/oncall":
            if not args:
                await self.send_direct("Usage: /oncall NAME (or /oncall off)")
                return
            val = " ".join(args).strip()
            if val.casefold() in {"off", "none", "clear"}:
                self.store.set_kv("oncall_name", None)
                await self.send_direct("On-call person cleared.")
            else:
                self.store.set_kv("oncall_name", val)
                await self.send_direct(f"On-call set to <b>{html.escape(val)}</b>.")
        elif cmd == "/pause":
            delta = _parse_duration(args[0]) if args else timedelta(hours=1)
            if delta is None:
                await self.send_direct("Usage: /pause 30m | 2h | 1d")
                return
            until = datetime.now().astimezone() + delta
            self.store.set_kv("pause_until", until.isoformat())
            await self.send_direct(f"⏸️ Alerts paused until <b>{until.strftime('%Y-%m-%d %H:%M')}</b>.")
        elif cmd == "/resume":
            self.store.set_kv("pause_until", None)
            await self.send_direct("▶️ Alerts resumed.")
        elif cmd == "/quiet":
            if not args:
                qs, qe = self.store.get_kv("quiet_start"), self.store.get_kv("quiet_end")
                await self.send_direct(f"Quiet hours: {qs}-{qe}" if qs and qe else "Quiet hours are off.")
            elif args[0].casefold() == "off":
                self.store.set_kv("quiet_start", None)
                self.store.set_kv("quiet_end", None)
                await self.send_direct("Quiet hours cleared.")
            else:
                parsed = _parse_quiet(args[0])
                if not parsed:
                    await self.send_direct("Usage: /quiet 23:00-08:00 or /quiet off")
                else:
                    self.store.set_kv("quiet_start", parsed[0].strftime("%H:%M"))
                    self.store.set_kv("quiet_end", parsed[1].strftime("%H:%M"))
                    await self.send_direct(f"🌙 Quiet hours set to {parsed[0].strftime('%H:%M')}-{parsed[1].strftime('%H:%M')}.")
        elif cmd == "/roles":
            guild = self.bot.get_guild(self.config.guild_id)
            labels: list[str] = []
            for rid in sorted(self.config.role_ids):
                role = guild.get_role(rid) if guild else None
                labels.append(f"@{role.name} ({rid})" if role else f"Unknown role ({rid})")
            await self.send_direct("<b>Monitored roles:</b>\n" + "\n".join(f"• {html.escape(l)}" for l in labels))
        elif cmd == "/summary":
            await self.send_direct(self.format_summary_text())
        elif cmd == "/test":
            await self.send_direct("<b>✅ Test alert</b>\nTbBot Telegram delivery is working.")
        else:
            await self.send_direct("Unknown command. Use /help.")

    async def _daily_summary_loop(self) -> None:
        while True:
            now = datetime.now().astimezone()
            target = datetime.combine(now.date(), self.config.daily_summary_time).astimezone()
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep(max(1.0, (target - now).total_seconds()))
            with contextlib.suppress(Exception):
                await self.send_direct(self.format_summary_text(target.date()))
