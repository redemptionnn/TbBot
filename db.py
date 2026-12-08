"""SQLite storage for TrustBridge Escrow reputation & guild configuration."""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.getenv("DB_PATH", str(Path(__file__).parent / "vouches.db"))).expanduser()


@contextmanager
def get_conn():
    """Yield an auto-committing SQLite connection with row factory enabled."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: tuple[tuple[str, str], ...]) -> None:
    """Add any missing columns to an existing SQLite table."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for col_name, col_def in columns:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def init_db() -> None:
    """Create required database tables and apply lightweight column migrations."""
    global DB_PATH
    try:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        fallback = Path(__file__).parent / "vouches.db"
        print(f"⚠️ Could not access DB_PATH ({DB_PATH}): {exc}. Falling back to {fallback}")
        DB_PATH = fallback
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vouches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                voucher_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                amount REAL NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT 'EUR',
                rating INTEGER NOT NULL DEFAULT 5,
                comment TEXT NOT NULL,
                proof_url TEXT,
                created_at TEXT NOT NULL,
                voucher_name TEXT,
                target_name TEXT,
                deal_text TEXT,
                ticket_channel_id INTEGER,
                posted_channel_id INTEGER,
                posted_message_id INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id INTEGER PRIMARY KEY,
                vouch_channel_id INTEGER,
                min_account_age_days INTEGER NOT NULL DEFAULT 7,
                vouch_mode TEXT NOT NULL DEFAULT 'strict',
                ticket_category_id INTEGER,
                owner_role_id INTEGER,
                middleman_role_id INTEGER,
                deal_log_channel_id INTEGER,
                commands_channel_id INTEGER,
                verified_trader_role_id INTEGER,
                vip_trader_role_id INTEGER,
                stats_category_id INTEGER,
                stats_members_channel_id INTEGER,
                stats_vouches_channel_id INTEGER,
                stats_volume_channel_id INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ticket_unlocks (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER PRIMARY KEY,
                unlocked_by INTEGER NOT NULL,
                default_target_id INTEGER,
                unlocked_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS middleman_profiles (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                collateral TEXT,
                payment_methods TEXT,
                notes TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bump_reminders (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER,
                last_bumped_at INTEGER,
                last_bumped_by INTEGER,
                next_bump_at INTEGER,
                reminded INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                role_ids TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS monitor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_utc TEXT NOT NULL,
                event_type TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                category_id INTEGER,
                category_name TEXT NOT NULL DEFAULT '',
                channel_id INTEGER,
                channel_name TEXT NOT NULL DEFAULT '',
                user_id INTEGER,
                user_name TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                link TEXT NOT NULL DEFAULT '',
                suppressed INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_monitor_events_ts ON monitor_events(ts_utc)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS monitor_kv (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS monitor_staff (
                user_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                available INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )

        _ensure_columns(
            conn,
            "vouches",
            (
                ("voucher_name", "TEXT"),
                ("target_name", "TEXT"),
                ("deal_text", "TEXT"),
                ("ticket_channel_id", "INTEGER"),
                ("posted_channel_id", "INTEGER"),
                ("posted_message_id", "INTEGER"),
            ),
        )
        _ensure_columns(
            conn,
            "guild_settings",
            (
                ("vouch_mode", "TEXT NOT NULL DEFAULT 'strict'"),
                ("ticket_category_id", "INTEGER"),
                ("owner_role_id", "INTEGER"),
                ("middleman_role_id", "INTEGER"),
                ("deal_log_channel_id", "INTEGER"),
                ("commands_channel_id", "INTEGER"),
                ("verified_trader_role_id", "INTEGER"),
                ("vip_trader_role_id", "INTEGER"),
                ("stats_category_id", "INTEGER"),
                ("stats_members_channel_id", "INTEGER"),
                ("stats_vouches_channel_id", "INTEGER"),
                ("stats_volume_channel_id", "INTEGER"),
            ),
        )


def add_vouch(
    guild_id: int,
    voucher_id: int,
    target_id: int,
    amount: float,
    currency: str,
    rating: int,
    comment: str,
    proof_url: str | None = None,
    voucher_name: str | None = None,
    target_name: str | None = None,
    deal_text: str | None = None,
    ticket_channel_id: int | None = None,
) -> int:
    """Insert a verified vouch record and return its unique ID."""
    created_at = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO vouches (
                guild_id, voucher_id, target_id, amount,
                currency, rating, comment, proof_url, created_at,
                voucher_name, target_name, deal_text, ticket_channel_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                voucher_id,
                target_id,
                amount,
                currency,
                rating,
                comment,
                proof_url,
                created_at,
                voucher_name,
                target_name,
                deal_text,
                ticket_channel_id,
            ),
        )
        return int(cursor.lastrowid)


def set_vouch_message_ref(vouch_id: int, channel_id: int, message_id: int) -> None:
    """Record the Discord channel & message ID where a vouch embed was posted."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE vouches SET posted_channel_id = ?, posted_message_id = ? WHERE id = ?",
            (channel_id, message_id, vouch_id),
        )


def get_vouch_by_id(guild_id: int, vouch_id: int) -> dict | None:
    """Fetch a single vouch record by ID within a guild."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM vouches WHERE guild_id = ? AND id = ?",
            (guild_id, vouch_id),
        ).fetchone()
        return dict(row) if row else None


def get_next_vouch_id() -> int:
    """Return the next sequential vouch ID without inserting a record."""
    with get_conn() as conn:
        seq = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = 'vouches'"
        ).fetchone()
        if seq:
            return int(seq["seq"]) + 1
        row = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS next_id FROM vouches").fetchone()
        return int(row["next_id"])


def get_custom_target_vouch_count(guild_id: int, target_name: str) -> int:
    """Count vouches recorded for a custom (non-member) target name."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM vouches
            WHERE guild_id = ? AND target_id = 0 AND LOWER(target_name) = LOWER(?)
            """,
            (guild_id, target_name),
        ).fetchone()
        return int(row["cnt"]) if row else 0


def delete_vouch(guild_id: int, vouch_id: int) -> bool:
    """Delete a vouch by ID within a guild. Returns True if a row was removed."""
    with get_conn() as conn:
        cursor = conn.execute(
            "DELETE FROM vouches WHERE guild_id = ? AND id = ?",
            (guild_id, vouch_id),
        )
        return cursor.rowcount > 0


def delete_user_vouches(
    guild_id: int,
    *,
    target_id: int | None = None,
    target_name: str | None = None,
) -> list[dict]:
    """Delete all vouches for a target member or custom target name and return deleted message refs."""
    with get_conn() as conn:
        if target_id is not None and target_id > 0:
            rows = conn.execute(
                "SELECT id, posted_channel_id, posted_message_id FROM vouches WHERE guild_id = ? AND target_id = ?",
                (guild_id, target_id),
            ).fetchall()
            conn.execute(
                "DELETE FROM vouches WHERE guild_id = ? AND target_id = ?",
                (guild_id, target_id),
            )
            return [dict(r) for r in rows]

        if target_name:
            rows = conn.execute(
                """
                SELECT id, posted_channel_id, posted_message_id
                FROM vouches
                WHERE guild_id = ? AND target_id = 0 AND LOWER(target_name) = LOWER(?)
                """,
                (guild_id, target_name),
            ).fetchall()
            conn.execute(
                """
                DELETE FROM vouches
                WHERE guild_id = ? AND target_id = 0 AND LOWER(target_name) = LOWER(?)
                """,
                (guild_id, target_name),
            )
            return [dict(r) for r in rows]

        return []


def reset_all_vouches(guild_id: int) -> list[dict]:
    """Delete all vouches & ticket unlocks for a guild, returning deleted message refs."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, posted_channel_id, posted_message_id FROM vouches WHERE guild_id = ?",
            (guild_id,),
        ).fetchall()
        conn.execute("DELETE FROM vouches WHERE guild_id = ?", (guild_id,))
        conn.execute("DELETE FROM ticket_unlocks WHERE guild_id = ?", (guild_id,))
        remaining = conn.execute("SELECT COUNT(*) AS cnt FROM vouches").fetchone()["cnt"]
        if remaining == 0:
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'vouches'")
        return [dict(r) for r in rows]


def has_user_vouched_in_ticket(guild_id: int, ticket_channel_id: int, voucher_id: int) -> bool:
    """Return True if a user has already submitted a vouch inside the given ticket channel."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM vouches
            WHERE guild_id = ? AND ticket_channel_id = ? AND voucher_id = ?
            LIMIT 1
            """,
            (guild_id, ticket_channel_id, voucher_id),
        ).fetchone()
        return row is not None


def unlock_ticket(
    guild_id: int,
    channel_id: int,
    unlocked_by: int,
    default_target_id: int | None = None,
) -> None:
    """Mark a ticket channel as trade-completed so participants can submit 1 vouch each."""
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO ticket_unlocks (guild_id, channel_id, unlocked_by, default_target_id, unlocked_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                unlocked_by = excluded.unlocked_by,
                default_target_id = excluded.default_target_id,
                unlocked_at = excluded.unlocked_at
            """,
            (guild_id, channel_id, unlocked_by, default_target_id, now),
        )


def get_ticket_unlock(guild_id: int, channel_id: int) -> dict | None:
    """Return unlock metadata if the ticket channel has been unlocked for vouching."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM ticket_unlocks WHERE guild_id = ? AND channel_id = ?",
            (guild_id, channel_id),
        ).fetchone()
        return dict(row) if row else None


def get_user_stats(guild_id: int, user_id: int) -> dict:
    """Return aggregate vouch stats, currency breakdown, and recent vouches for a user."""
    with get_conn() as conn:
        summary = conn.execute(
            """
            SELECT
                COUNT(*) AS total_vouches,
                COALESCE(AVG(rating), 0) AS avg_rating,
                COALESCE(SUM(amount), 0) AS total_amount
            FROM vouches
            WHERE guild_id = ? AND target_id = ?
            """,
            (guild_id, user_id),
        ).fetchone()

        by_currency = conn.execute(
            """
            SELECT currency, COALESCE(SUM(amount), 0) AS subtotal
            FROM vouches
            WHERE guild_id = ? AND target_id = ? AND amount > 0
            GROUP BY currency
            ORDER BY subtotal DESC
            """,
            (guild_id, user_id),
        ).fetchall()

        recent = conn.execute(
            """
            SELECT id, voucher_id, voucher_name, amount, currency, deal_text, rating, comment, created_at
            FROM vouches
            WHERE guild_id = ? AND target_id = ?
            ORDER BY id DESC
            LIMIT 3
            """,
            (guild_id, user_id),
        ).fetchall()

        return {
            "total_vouches": summary["total_vouches"],
            "avg_rating": round(float(summary["avg_rating"]), 2),
            "total_amount": float(summary["total_amount"]),
            "currencies": [(r["currency"], float(r["subtotal"])) for r in by_currency],
            "recent": [dict(r) for r in recent],
        }


def get_leaderboard(guild_id: int, limit: int = 10) -> list[dict]:
    """Return top vouched members in a guild ordered by vouch count then volume."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                target_id,
                COUNT(*) AS total_vouches,
                COALESCE(AVG(rating), 0) AS avg_rating,
                COALESCE(SUM(amount), 0) AS total_amount
            FROM vouches
            WHERE guild_id = ? AND target_id > 0
            GROUP BY target_id
            ORDER BY total_vouches DESC, total_amount DESC
            LIMIT ?
            """,
            (guild_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def get_user_trade_count(guild_id: int, user_id: int) -> int:
    """Count total verified trades a user participated in (received or submitted)."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM vouches
            WHERE guild_id = ? AND (target_id = ? OR voucher_id = ?)
            """,
            (guild_id, user_id, user_id),
        ).fetchone()
        return int(row["cnt"]) if row else 0


def get_all_trader_ids(guild_id: int) -> list[int]:
    """Return distinct positive Discord user IDs who participated in any vouch."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT target_id AS uid FROM vouches WHERE guild_id = ? AND target_id > 0
            UNION
            SELECT voucher_id AS uid FROM vouches WHERE guild_id = ? AND voucher_id > 0
            """,
            (guild_id, guild_id),
        ).fetchall()
        return [int(r["uid"]) for r in rows]


def get_guild_overview_stats(guild_id: int) -> dict:
    """Return total vouches and aggregate positive volume for server stat channels."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_vouches,
                COALESCE(SUM(CASE WHEN amount > 0 THEN amount ELSE 0 END), 0) AS total_volume
            FROM vouches
            WHERE guild_id = ?
            """,
            (guild_id,),
        ).fetchone()
        return {
            "total_vouches": int(row["total_vouches"]) if row else 0,
            "total_volume": float(row["total_volume"]) if row else 0.0,
        }


def set_mm_profile(
    guild_id: int,
    user_id: int,
    collateral: str | None = None,
    payment_methods: str | None = None,
    notes: str | None = None,
) -> None:
    """Persist verified Middleman collateral, supported payment methods, and notes."""
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO middleman_profiles (guild_id, user_id, collateral, payment_methods, notes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET
                collateral = excluded.collateral,
                payment_methods = excluded.payment_methods,
                notes = excluded.notes,
                updated_at = excluded.updated_at
            """,
            (guild_id, user_id, collateral, payment_methods, notes, now),
        )


def get_mm_profile(guild_id: int, user_id: int) -> dict | None:
    """Fetch stored Middleman verification metadata if present."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM middleman_profiles WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        return dict(row) if row else None


def remove_mm_profile(guild_id: int, user_id: int) -> bool:
    """Remove stored Middleman verification metadata."""
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM middleman_profiles WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return cur.rowcount > 0


DEFAULT_SETTINGS = {
    "vouch_channel_id": None,
    "min_account_age_days": 7,
    "vouch_mode": "strict",
    "ticket_category_id": None,
    "owner_role_id": None,
    "middleman_role_id": None,
    "deal_log_channel_id": None,
    "commands_channel_id": None,
    "verified_trader_role_id": None,
    "vip_trader_role_id": None,
    "stats_category_id": None,
    "stats_members_channel_id": None,
    "stats_vouches_channel_id": None,
    "stats_volume_channel_id": None,
}

ALLOWED_SETTING_COLUMNS = frozenset(DEFAULT_SETTINGS.keys())


def get_settings(guild_id: int) -> dict:
    """Fetch guild configuration, falling back to safe defaults."""
    cols_sql = ", ".join(DEFAULT_SETTINGS.keys())
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT {cols_sql} FROM guild_settings WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if row:
            merged = dict(DEFAULT_SETTINGS)
            merged.update(dict(row))
            return merged
        return dict(DEFAULT_SETTINGS)


def update_setting(guild_id: int, column: str, value: int | str | None) -> None:
    """Persist a single guild setting safely via an explicit column allowlist."""
    if column not in ALLOWED_SETTING_COLUMNS:
        raise ValueError(f"Unsupported guild setting: {column}")
    with get_conn() as conn:
        conn.execute(
            f"""
            INSERT INTO guild_settings (guild_id, {column})
            VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET {column} = excluded.{column}
            """,
            (guild_id, value),
        )


def set_vouch_channel(guild_id: int, channel_id: int | None) -> None:
    """Persist the target channel ID for vouch embeds."""
    update_setting(guild_id, "vouch_channel_id", channel_id)


def set_min_account_age(guild_id: int, days: int) -> None:
    """Persist the minimum Discord account age (in days) allowed to submit a vouch."""
    update_setting(guild_id, "min_account_age_days", days)


def set_vouch_mode(guild_id: int, mode: str) -> None:
    """Persist vouch gating mode: 'strict', 'ticket_only', or 'anywhere'."""
    update_setting(guild_id, "vouch_mode", mode)


def set_ticket_category(guild_id: int, category_id: int | None) -> None:
    """Persist the Discord category ID containing active escrow tickets."""
    update_setting(guild_id, "ticket_category_id", category_id)


def set_owner_role(guild_id: int, role_id: int | None) -> None:
    """Persist the exclusive Owner role allowed to run owner-only commands."""
    update_setting(guild_id, "owner_role_id", role_id)


def set_middleman_role(guild_id: int, role_id: int | None) -> None:
    """Persist the Middleman role allowed to unlock completed trade tickets."""
    update_setting(guild_id, "middleman_role_id", role_id)


def set_deal_log_channel(guild_id: int, channel_id: int | None) -> None:
    """Persist the staff #deal-logs channel ID for automatic deal summaries."""
    update_setting(guild_id, "deal_log_channel_id", channel_id)


def set_commands_channel(guild_id: int, channel_id: int | None) -> None:
    """Persist the dedicated #bot-commands channel ID for public bot commands."""
    update_setting(guild_id, "commands_channel_id", channel_id)


def set_trader_roles(
    guild_id: int,
    verified_role_id: int | None,
    vip_role_id: int | None,
) -> None:
    """Persist role IDs automatically awarded after 1 and 10 verified trades."""
    update_setting(guild_id, "verified_trader_role_id", verified_role_id)
    update_setting(guild_id, "vip_trader_role_id", vip_role_id)


def set_stats_channels(
    guild_id: int,
    category_id: int | None,
    members_ch_id: int | None,
    vouches_ch_id: int | None,
    volume_ch_id: int | None,
) -> None:
    """Persist IDs for the top-of-server locked statistics voice channels."""
    update_setting(guild_id, "stats_category_id", category_id)
    update_setting(guild_id, "stats_members_channel_id", members_ch_id)
    update_setting(guild_id, "stats_vouches_channel_id", vouches_ch_id)
    update_setting(guild_id, "stats_volume_channel_id", volume_ch_id)


def get_bump_reminder(guild_id: int) -> dict | None:
    """Fetch bump reminder state and configuration for a guild."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM bump_reminders WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        return dict(row) if row else None


def configure_bump_reminder(
    guild_id: int,
    *,
    enabled: bool | None = None,
    channel_id: int | None = None,
    clear_channel: bool = False,
    role_ids: list[int] | None = None,
    clear_roles: bool = False,
) -> dict:
    """Create or update bump reminder settings for a guild."""
    existing = get_bump_reminder(guild_id) or {}
    new_enabled = existing.get("enabled", 1) if enabled is None else (1 if enabled else 0)
    if clear_channel:
        new_channel = None
    elif channel_id is not None:
        new_channel = channel_id
    else:
        new_channel = existing.get("channel_id")

    if clear_roles:
        new_roles = None
    elif role_ids is not None:
        new_roles = ",".join(str(rid) for rid in role_ids) if role_ids else None
    else:
        new_roles = existing.get("role_ids")

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO bump_reminders (guild_id, channel_id, enabled, role_ids)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                enabled = excluded.enabled,
                role_ids = excluded.role_ids
            """,
            (guild_id, new_channel, new_enabled, new_roles),
        )
    return get_bump_reminder(guild_id) or {}


def record_bump_event(
    guild_id: int,
    channel_id: int,
    next_bump_at: int,
    bumped_at: int | None = None,
    user_id: int | None = None,
) -> dict:
    """Record a Disboard bump cooldown target while preserving configured channel/roles."""
    existing = get_bump_reminder(guild_id)
    target_channel = (existing.get("channel_id") if existing else None) or channel_id
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO bump_reminders (
                guild_id, channel_id, last_bumped_at, last_bumped_by, next_bump_at, reminded, enabled
            )
            VALUES (?, ?, ?, ?, ?, 0, 1)
            ON CONFLICT(guild_id) DO UPDATE SET
                channel_id = COALESCE(bump_reminders.channel_id, excluded.channel_id),
                last_bumped_at = COALESCE(excluded.last_bumped_at, bump_reminders.last_bumped_at),
                last_bumped_by = COALESCE(excluded.last_bumped_by, bump_reminders.last_bumped_by),
                next_bump_at = excluded.next_bump_at,
                reminded = 0
            """,
            (guild_id, target_channel, bumped_at, user_id, next_bump_at),
        )
    return get_bump_reminder(guild_id) or {}


def get_due_bump_reminders(now_ts: int) -> list[dict]:
    """Return all enabled guilds whose bump cooldown has expired and has not yet pinged."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM bump_reminders
            WHERE enabled = 1
              AND reminded = 0
              AND next_bump_at IS NOT NULL
              AND next_bump_at <= ?
            """,
            (now_ts,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_bump_reminded(guild_id: int) -> None:
    """Mark the active bump cycle as reminded so it does not fire repeatedly."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE bump_reminders SET reminded = 1 WHERE guild_id = ?",
            (guild_id,),
        )
