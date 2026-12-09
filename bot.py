"""TrustBridge Official Escrow & Reputation Discord Bot."""

import asyncio
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands, ui
from discord.ext import commands, tasks
from dotenv import load_dotenv

import db
from telegram_monitor import TelegramMonitor

load_dotenv()

COLOR_EMERALD = 0x10B981
COLOR_GOLD = 0xF59E0B
COLOR_DARK = 0x0A0F1D
COLOR_ERROR = 0xEF4444

VERIFIED_TRADER_THRESHOLD = 1
VIP_TRADER_THRESHOLD = 10
STATS_REFRESH_COOLDOWN_SEC = 360
DISBOARD_BOT_ID = 302050872383242240
DISBOARD_COOLDOWN_SEC = 7200
BUMP_NOTIFICATION_CHANNEL_ID = 1579968686671007799
BUMP_WAIT_MINUTES_RE = re.compile(r"(\d+)\s+minutes?", re.IGNORECASE)
ROLE_MENTION_OR_ID_RE = re.compile(r"(?:<@&)?(\d{15,22})>?")

MENTION_OR_ID_RE = re.compile(r"^(?:<@!?(\d{15,22})>|(\d{15,22}))$")
AMOUNT_CURRENCY_RE = re.compile(
    r"^\s*([€$])?\s*([0-9][0-9,\s]*(?:\.[0-9]+)?)\s*([€$A-Za-z]{1,10})?\s*$"
)
SUPPORTED_SYMBOL_MAP = {"€": "EUR", "$": "USD"}

CURRENCY_CHOICES = [
    app_commands.Choice(name="EUR (€)", value="EUR"),
    app_commands.Choice(name="USD ($)", value="USD"),
    app_commands.Choice(name="LTC (Litecoin)", value="LTC"),
    app_commands.Choice(name="USDT", value="USDT"),
    app_commands.Choice(name="BTC (Bitcoin)", value="BTC"),
    app_commands.Choice(name="SOL (Solana)", value="SOL"),
]

RATING_CHOICES = [
    app_commands.Choice(name="⭐⭐⭐⭐⭐ (5/5)", value=5),
    app_commands.Choice(name="⭐⭐⭐⭐ (4/5)", value=4),
    app_commands.Choice(name="⭐⭐⭐ (3/5)", value=3),
    app_commands.Choice(name="⭐⭐ (2/5)", value=2),
    app_commands.Choice(name="⭐ (1/5)", value=1),
]

STAFF_BADGES = [
    ("founder", "👑 Head Middleman / Founder"),
    ("head middleman", "💎 Head Middleman"),
    ("senior middleman", "💎 Senior Middleman"),
    ("official middleman", "🛡️ Official Middleman"),
    ("vip trader", "🏆 VIP Trader"),
    ("verified trader", "⭐ Verified Trader"),
]


def make_embed(
    title: str | None = None,
    description: str | None = None,
    color: int = COLOR_EMERALD,
    guild: discord.Guild | None = None,
    footer_text: str = "TrustBridge Escrow • Verified Reputation",
) -> discord.Embed:
    """Create a consistently branded TrustBridge Discord embed."""
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    icon_url = guild.icon.url if guild and guild.icon else None
    embed.set_footer(text=footer_text, icon_url=icon_url)
    return embed


def format_amount(amount: float, currency: str) -> str:
    """Format deal value cleanly without trailing .00 on whole numbers."""
    if amount.is_integer():
        val = f"{amount:,.0f}"
    elif round(amount, 2) == round(amount, 6):
        val = f"{amount:,.2f}"
    else:
        val = f"{amount:,.6f}".rstrip("0").rstrip(".")
    symbols = {"EUR": "€", "USD": "$"}
    if currency in symbols:
        return f"{symbols[currency]}{val} {currency}"
    return f"{val} {currency}"


def build_vouch_embed(
    *,
    guild: discord.Guild,
    vouch_id: int,
    target_value: str,
    voucher_value: str,
    deal_display: str,
    stars_num: int,
    total_vouches: int,
    comment: str,
    thumbnail_url: str | None = None,
    proof_url: str | None = None,
) -> discord.Embed:
    """Build the standard TrustBridge Verified Escrow Vouch embed."""
    stars_display = "⭐" * stars_num
    embed = make_embed(
        title=f"🛡️ Verified Escrow Vouch #{vouch_id}",
        color=COLOR_EMERALD,
        guild=guild,
        footer_text=f"TrustBridge Escrow • Vouch ID #{vouch_id}",
    )
    if thumbnail_url:
        embed.set_thumbnail(url=thumbnail_url)
    embed.add_field(name="Middleman / Trader", value=target_value, inline=True)
    embed.add_field(name="Vouched By", value=voucher_value, inline=True)
    embed.add_field(name="Deal Value", value=f"**{deal_display}**", inline=True)
    embed.add_field(name="Rating", value=f"{stars_display} ({stars_num}/5)", inline=True)
    embed.add_field(name="Total Vouches", value=f"**{total_vouches}** Verified", inline=True)
    embed.add_field(name="Comment", value=f"> {comment.strip()}", inline=False)

    if proof_url:
        embed.set_image(url=proof_url)
    return embed


def format_custom_person(clean_name: str) -> str:
    """Format a manually entered (non-Discord-member) name to match vouch field layout."""
    if " " in clean_name:
        return f"**{clean_name}**\n`{clean_name}`"
    return f"@{clean_name}\n`{clean_name}`"


async def resolve_person(
    guild: discord.Guild,
    raw: str,
) -> tuple[int, str, str, str | None]:
    """Resolve a user mention, Discord ID, cached member name, or custom text name."""
    cleaned = raw.strip()
    match = MENTION_OR_ID_RE.match(cleaned)
    if match:
        uid = int(match.group(1) or match.group(2))
        member = guild.get_member(uid)
        if not member:
            try:
                member = await guild.fetch_member(uid)
            except (discord.NotFound, discord.HTTPException):
                member = None
        if member:
            return member.id, f"{member.mention}\n`{member.name}`", member.name, member.display_avatar.url

        try:
            user = await bot.fetch_user(uid)
            return user.id, f"{user.mention}\n`{user.name}`", user.name, user.display_avatar.url
        except (discord.NotFound, discord.HTTPException):
            return uid, f"<@{uid}>\n`{uid}`", str(uid), None

    needle = cleaned.lstrip("@").strip()
    lowered = needle.lower()
    for member in guild.members:
        if member.name.lower() == lowered or member.display_name.lower() == lowered:
            return member.id, f"{member.mention}\n`{member.name}`", member.name, member.display_avatar.url

    display_name = needle or "Unknown"
    return 0, format_custom_person(display_name), display_name, None


def parse_trade_info(raw: str) -> tuple[float, str, str, str | None]:
    """Parse deal value like '150 EUR', '2.5 LTC', '0', or custom freeform trade text."""
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() in {"0", "free", "free / non-monetary", "non-monetary"}:
        return 0.0, "EUR", "Free / Non-Monetary", None

    match = AMOUNT_CURRENCY_RE.match(cleaned)
    if match:
        prefix_sym, num_str, suffix_tok = match.groups()
        try:
            amount = float(num_str.replace(",", "").replace(" ", ""))
        except ValueError:
            amount = -1.0

        if amount == 0:
            return 0.0, "EUR", "Free / Non-Monetary", None

        if amount > 0:
            if suffix_tok:
                currency = SUPPORTED_SYMBOL_MAP.get(suffix_tok, suffix_tok.upper())
            elif prefix_sym:
                currency = SUPPORTED_SYMBOL_MAP.get(prefix_sym, "EUR")
            else:
                currency = "EUR"
            return amount, currency, format_amount(amount, currency), None

    return 0.0, "CUSTOM", cleaned, cleaned


async def dispatch_custom_vouch(
    *,
    interaction: discord.Interaction,
    target_channel: discord.TextChannel,
    middleman_raw: str,
    vouched_by_raw: str,
    trade_info_raw: str,
    comment_raw: str,
    stars_num: int,
    proof_url: str | None = None,
    save_to_db: bool = True,
    total_vouches_override: int | None = None,
) -> None:
    """Resolve custom vouch details, persist optionally to DB, and post identical vouch embed."""
    if not interaction.guild:
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return

    comment = comment_raw.strip()
    if len(comment) < 3:
        await interaction.response.send_message("❌ Comment must be at least 3 characters long.", ephemeral=True)
        return

    if proof_url and not proof_url.startswith(("http://", "https://")):
        await interaction.response.send_message(
            "❌ Proof image URL must start with `http://` or `https://`.",
            ephemeral=True,
        )
        return

    target_id, target_value, target_name, target_avatar = await resolve_person(interaction.guild, middleman_raw)
    voucher_id, voucher_value, voucher_name, _ = await resolve_person(interaction.guild, vouched_by_raw)
    amount, currency, deal_display, deal_text = parse_trade_info(trade_info_raw)

    if save_to_db:
        vouch_id = db.add_vouch(
            guild_id=interaction.guild.id,
            voucher_id=voucher_id,
            target_id=target_id,
            amount=amount,
            currency=currency,
            rating=stars_num,
            comment=comment,
            proof_url=proof_url,
            voucher_name=voucher_name,
            target_name=target_name,
            deal_text=deal_text,
        )
    else:
        vouch_id = db.get_next_vouch_id()

    if total_vouches_override is not None:
        total_vouches = total_vouches_override
    elif target_id > 0:
        existing = db.get_user_stats(interaction.guild.id, target_id)["total_vouches"]
        total_vouches = existing if save_to_db else existing + 1
    else:
        existing = db.get_custom_target_vouch_count(interaction.guild.id, target_name)
        total_vouches = existing if save_to_db else existing + 1

    fallback_icon = interaction.guild.icon.url if interaction.guild.icon else None
    embed = build_vouch_embed(
        guild=interaction.guild,
        vouch_id=vouch_id,
        target_value=target_value,
        voucher_value=voucher_value,
        deal_display=deal_display,
        stars_num=stars_num,
        total_vouches=total_vouches,
        comment=comment,
        thumbnail_url=target_avatar or fallback_icon,
        proof_url=proof_url,
    )

    try:
        posted = await target_channel.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        if save_to_db:
            db.delete_vouch(interaction.guild.id, vouch_id)
        await interaction.response.send_message(
            f"❌ Missing permissions to send embeds in {target_channel.mention}.",
            ephemeral=True,
        )
        return

    if save_to_db:
        db.set_vouch_message_ref(vouch_id, posted.channel.id, posted.id)
        if target_id > 0:
            await sync_trader_roles(interaction.guild, target_id)
        if voucher_id > 0:
            await sync_trader_roles(interaction.guild, voucher_id)
        schedule_stats_refresh(interaction.guild)

    mode_note = "saved to DB" if save_to_db else "visual only (not saved to DB)"
    await interaction.response.send_message(
        f"✅ Custom vouch `#{vouch_id}` posted in {target_channel.mention} ({mode_note}) ([View Vouch]({posted.jump_url})).",
        ephemeral=True,
    )


def is_owner(guild: discord.Guild, member: discord.Member) -> bool:
    """Return True if member is the Discord server owner or holds the configured Owner role."""
    if member.id == guild.owner_id:
        return True
    owner_role_id = db.get_settings(guild.id)["owner_role_id"]
    if owner_role_id:
        return any(role.id == owner_role_id for role in member.roles)
    return False


async def require_owner(interaction: discord.Interaction) -> bool:
    """Ensure the interaction caller holds the Owner role (or is the server owner)."""
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return False
    if not is_owner(interaction.guild, interaction.user):
        await interaction.response.send_message(
            "❌ This command is restricted to the **Owner** role only.",
            ephemeral=True,
        )
        return False
    return True


def is_middleman_or_owner(guild: discord.Guild, member: discord.Member) -> bool:
    """Return True if member is the Owner or holds a Middleman role."""
    if is_owner(guild, member):
        return True
    mm_role_id = db.get_settings(guild.id)["middleman_role_id"]
    if mm_role_id:
        return any(role.id == mm_role_id for role in member.roles)
    return any("middleman" in role.name.lower() for role in member.roles)


def is_ticket_channel(channel: discord.abc.GuildChannel | discord.Thread | None, settings: dict) -> bool:
    """Check whether a channel belongs to the configured ticket category or ticket naming."""
    ticket_cat_id = settings.get("ticket_category_id")
    if isinstance(channel, discord.TextChannel):
        if ticket_cat_id:
            return channel.category_id == ticket_cat_id
        return channel.name.lower().startswith(("ticket-", "escrow-", "mm-"))
    if isinstance(channel, discord.Thread) and ticket_cat_id and channel.parent:
        return channel.parent.category_id == ticket_cat_id
    return False


def validate_vouch_gate(interaction: discord.Interaction, settings: dict) -> str | None:
    """Return an error string if the user cannot vouch in this channel/state, else None."""
    if not interaction.guild or not interaction.channel:
        return "This command can only be used inside a server."

    mode = settings.get("vouch_mode", "strict")
    if mode == "anywhere":
        return None

    if not is_ticket_channel(interaction.channel, settings):
        return "❌ Vouches can only be submitted inside an active **Escrow Ticket** after a completed deal."

    if mode == "strict" and not db.get_ticket_unlock(interaction.guild.id, interaction.channel.id):
        return (
            "❌ This trade has not been marked complete yet. Ask your **Middleman** to run "
            "`/unlock-vouch` once the deal is finished."
        )

    if db.has_user_vouched_in_ticket(interaction.guild.id, interaction.channel.id, interaction.user.id):
        return "❌ You have already submitted your verified vouch for this ticket."

    return None


async def cleanup_deleted_messages(guild: discord.Guild, rows: list[dict]) -> int:
    """Best-effort deletion of previously posted Discord vouch embeds for removed records."""
    deleted_count = 0
    for row in rows:
        ch_id = row.get("posted_channel_id")
        msg_id = row.get("posted_message_id")
        if not ch_id or not msg_id:
            continue
        channel = guild.get_channel(ch_id)
        if not isinstance(channel, discord.TextChannel):
            continue
        try:
            await channel.get_partial_message(msg_id).delete()
            deleted_count += 1
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            continue
    return deleted_count


async def log_deal_if_configured(
    *,
    guild: discord.Guild,
    settings: dict,
    vouch_id: int,
    target: discord.Member,
    voucher: discord.Member,
    deal_display: str,
    stars_num: int,
    source_channel: discord.abc.GuildChannel | discord.Thread | None,
    jump_url: str,
) -> None:
    """Post a compact audit entry in #deal-logs if configured."""
    log_ch_id = settings.get("deal_log_channel_id")
    if not log_ch_id:
        return
    log_channel = guild.get_channel(log_ch_id)
    if not isinstance(log_channel, discord.TextChannel):
        return
    src_mention = getattr(source_channel, "mention", "Unknown")
    embed = make_embed(
        title=f"📊 Verified Deal Logged • Vouch #{vouch_id}",
        color=COLOR_DARK,
        guild=guild,
        footer_text=f"TrustBridge Audit Log • Vouch #{vouch_id}",
    )
    embed.add_field(name="Middleman / Trader", value=f"{target.mention} (`{target.name}`)", inline=True)
    embed.add_field(name="Vouched By", value=f"{voucher.mention} (`{voucher.name}`)", inline=True)
    embed.add_field(name="Deal Value", value=f"**{deal_display}**", inline=True)
    embed.add_field(name="Rating", value=f"{'⭐' * stars_num} ({stars_num}/5)", inline=True)
    embed.add_field(name="Origin", value=f"{src_mention} • [View Vouch]({jump_url})", inline=True)
    try:
        await log_channel.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException):
        pass


async def submit_verified_vouch(
    *,
    interaction: discord.Interaction,
    target: discord.Member,
    amount: float,
    currency: str,
    deal_display: str,
    deal_text: str | None,
    stars_num: int,
    comment: str,
    proof_url: str | None = None,
) -> None:
    """Validate gate, persist verified vouch, post embed, and notify caller."""
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return

    if target.id == interaction.user.id:
        await interaction.response.send_message("❌ You cannot submit a vouch for yourself.", ephemeral=True)
        return

    if target.bot:
        await interaction.response.send_message("❌ You cannot submit a vouch for a bot.", ephemeral=True)
        return

    settings = db.get_settings(interaction.guild.id)
    gate_error = validate_vouch_gate(interaction, settings)
    if gate_error:
        await interaction.response.send_message(gate_error, ephemeral=True)
        return

    min_days = settings["min_account_age_days"]
    account_age_days = (datetime.now(timezone.utc) - interaction.user.created_at).days
    if account_age_days < min_days:
        await interaction.response.send_message(
            f"❌ Anti-spam protection: Your Discord account must be at least **{min_days} days** old to leave a vouch.",
            ephemeral=True,
        )
        return

    ticket_ch_id = interaction.channel_id if is_ticket_channel(interaction.channel, settings) else None
    vouch_id = db.add_vouch(
        guild_id=interaction.guild.id,
        voucher_id=interaction.user.id,
        target_id=target.id,
        amount=amount,
        currency=currency,
        rating=stars_num,
        comment=comment.strip(),
        proof_url=proof_url,
        voucher_name=interaction.user.name,
        target_name=target.name,
        deal_text=deal_text,
        ticket_channel_id=ticket_ch_id,
    )

    stats = db.get_user_stats(interaction.guild.id, target.id)
    embed = build_vouch_embed(
        guild=interaction.guild,
        vouch_id=vouch_id,
        target_value=f"{target.mention}\n`{target.name}`",
        voucher_value=f"{interaction.user.mention}\n`{interaction.user.name}`",
        deal_display=deal_display,
        stars_num=stars_num,
        total_vouches=stats["total_vouches"],
        comment=comment.strip(),
        thumbnail_url=target.display_avatar.url,
        proof_url=proof_url,
    )

    target_channel_id = settings["vouch_channel_id"]
    target_channel = interaction.guild.get_channel(target_channel_id) if target_channel_id else None

    if isinstance(target_channel, discord.TextChannel) and target_channel.id != interaction.channel_id:
        try:
            posted = await target_channel.send(embed=embed)
            db.set_vouch_message_ref(vouch_id, posted.channel.id, posted.id)
            await sync_trader_roles(interaction.guild, target.id)
            await sync_trader_roles(interaction.guild, interaction.user.id)
            schedule_stats_refresh(interaction.guild)
            await log_deal_if_configured(
                guild=interaction.guild,
                settings=settings,
                vouch_id=vouch_id,
                target=target,
                voucher=interaction.user,
                deal_display=deal_display,
                stars_num=stars_num,
                source_channel=interaction.channel,
                jump_url=posted.jump_url,
            )
            await interaction.response.send_message(
                f"✅ Thank you! Your verified vouch (`#{vouch_id}`) has been recorded in {target_channel.mention} ([View Vouch]({posted.jump_url})).",
                ephemeral=True,
            )
            return
        except discord.Forbidden:
            pass

    await interaction.response.send_message(embed=embed)
    try:
        posted_msg = await interaction.original_response()
        db.set_vouch_message_ref(vouch_id, posted_msg.channel.id, posted_msg.id)
        await sync_trader_roles(interaction.guild, target.id)
        await sync_trader_roles(interaction.guild, interaction.user.id)
        schedule_stats_refresh(interaction.guild)
        await log_deal_if_configured(
            guild=interaction.guild,
            settings=settings,
            vouch_id=vouch_id,
            target=target,
            voucher=interaction.user,
            deal_display=deal_display,
            stars_num=stars_num,
            source_channel=interaction.channel,
            jump_url=posted_msg.jump_url,
        )
    except discord.HTTPException:
        pass


def resolve_trader_role(
    guild: discord.Guild,
    explicit_role_id: int | None,
    fallback_keyword: str,
) -> discord.Role | None:
    """Resolve a milestone trader role by configured ID or role name keyword."""
    if explicit_role_id:
        role = guild.get_role(explicit_role_id)
        if role:
            return role
    needle = fallback_keyword.lower()
    for role in guild.roles:
        if needle in role.name.lower():
            return role
    return None


async def sync_trader_roles(guild: discord.Guild, user_id: int) -> tuple[bool, bool]:
    """Award Verified Trader (1+ trade) and VIP Trader (10+ trades) automatically."""
    if user_id <= 0:
        return False, False
    member = guild.get_member(user_id)
    if not member:
        try:
            member = await guild.fetch_member(user_id)
        except (discord.NotFound, discord.HTTPException):
            return False, False
    if member.bot:
        return False, False

    settings = db.get_settings(guild.id)
    trade_count = db.get_user_trade_count(guild.id, user_id)
    verified_role = resolve_trader_role(guild, settings.get("verified_trader_role_id"), "verified trader")
    vip_role = resolve_trader_role(guild, settings.get("vip_trader_role_id"), "vip trader")

    to_add: list[discord.Role] = []
    added_verified = False
    added_vip = False

    if trade_count >= VERIFIED_TRADER_THRESHOLD and verified_role and verified_role not in member.roles:
        to_add.append(verified_role)
        added_verified = True
    if trade_count >= VIP_TRADER_THRESHOLD and vip_role and vip_role not in member.roles:
        to_add.append(vip_role)
        added_vip = True

    if to_add:
        try:
            await member.add_roles(*to_add, reason=f"TrustBridge milestone ({trade_count} verified trade(s))")
        except (discord.Forbidden, discord.HTTPException):
            return False, False

    return added_verified, added_vip


def is_official_middleman(guild: discord.Guild, member: discord.Member) -> bool:
    """Return True if member holds an official Middleman/Founder/Owner role or DB profile."""
    if is_middleman_or_owner(guild, member):
        return True
    if db.get_mm_profile(guild.id, member.id):
        return True
    staff_keywords = ("founder", "head middleman", "senior middleman", "official middleman", "middleman")
    return any(any(k in r.name.lower() for k in staff_keywords) for r in member.roles)


async def check_commands_channel(
    interaction: discord.Interaction,
    *,
    allow_tickets: bool = True,
) -> bool:
    """Restrict public utility commands to #bot-commands (and optionally active tickets)."""
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return True
    if is_owner(interaction.guild, interaction.user):
        return True

    settings = db.get_settings(interaction.guild.id)
    cmd_ch_id = settings.get("commands_channel_id")
    if not cmd_ch_id:
        return True

    if interaction.channel_id == cmd_ch_id:
        return True
    if allow_tickets and is_ticket_channel(interaction.channel, settings):
        return True

    cmd_ch = interaction.guild.get_channel(cmd_ch_id)
    target_hint = cmd_ch.mention if isinstance(cmd_ch, discord.TextChannel) else "the designated bot-commands channel"
    await interaction.response.send_message(
        f"❌ Please use {target_hint} for bot commands.",
        ephemeral=True,
    )
    return False


async def update_guild_stats_channels(guild: discord.Guild, *, force: bool = False) -> bool:
    """Rename the top-of-server locked voice channels with fresh server & escrow stats."""
    settings = db.get_settings(guild.id)
    ch_members_id = settings.get("stats_members_channel_id")
    ch_vouches_id = settings.get("stats_vouches_channel_id")
    ch_volume_id = settings.get("stats_volume_channel_id")
    if not any((ch_members_id, ch_vouches_id, ch_volume_id)):
        return False

    now = time.monotonic()
    last = bot.last_stats_sync.get(guild.id, 0.0)
    if not force and (now - last) < STATS_REFRESH_COOLDOWN_SEC:
        return False

    bot.last_stats_sync[guild.id] = now
    overview = db.get_guild_overview_stats(guild.id)
    member_count = guild.member_count or len(guild.members)

    targets = (
        (ch_members_id, f"👥 Members: {member_count:,}"),
        (ch_vouches_id, f"🛡️ Verified Deals: {overview['total_vouches']:,}"),
        (ch_volume_id, f"💰 Volume: €{overview['total_volume']:,.0f}"),
    )
    updated_any = False
    for ch_id, desired_name in targets:
        if not ch_id:
            continue
        channel = guild.get_channel(ch_id)
        if not isinstance(channel, discord.VoiceChannel):
            continue
        if channel.name == desired_name:
            continue
        try:
            await channel.edit(name=desired_name, reason="TrustBridge live server stats")
            updated_any = True
        except (discord.Forbidden, discord.HTTPException):
            continue
    return updated_any


def schedule_stats_refresh(guild: discord.Guild) -> None:
    """Schedule a debounced stats channel refresh that respects Discord's rename rate limits."""
    settings = db.get_settings(guild.id)
    if not any((
        settings.get("stats_members_channel_id"),
        settings.get("stats_vouches_channel_id"),
        settings.get("stats_volume_channel_id"),
    )):
        return

    existing_task = bot.pending_stats_tasks.get(guild.id)
    if existing_task and not existing_task.done():
        return

    async def _runner() -> None:
        try:
            elapsed = time.monotonic() - bot.last_stats_sync.get(guild.id, 0.0)
            wait_sec = max(0.0, STATS_REFRESH_COOLDOWN_SEC - elapsed)
            if wait_sec > 0:
                await asyncio.sleep(wait_sec)
            await update_guild_stats_channels(guild, force=True)
        except asyncio.CancelledError:
            pass

    bot.pending_stats_tasks[guild.id] = asyncio.create_task(_runner())


def calculate_escrow_fee(amount: float) -> tuple[float, str]:
    """Compute official TrustBridge escrow fee and tier label for a deal value."""
    if amount <= 20:
        return 0.0, "€0 – €20 (FREE)"
    if amount <= 100:
        return 5.0, "€21 – €100 (€5.00 Flat)"
    if amount <= 500:
        return max(3.0, round(amount * 0.04, 2)), "€101 – €500 (4.0%)"
    if amount <= 1500:
        return round(amount * 0.03, 2), "€501 – €1,500 (3.0%)"
    return round(amount * 0.02, 2), "€1,500+ (2.0% VIP)"


def resolve_badge(member: discord.Member) -> str:
    """Determine highest TrustBridge display badge from a member's Discord roles."""
    role_names = {r.name.lower() for r in member.roles}
    for keyword, label in STAFF_BADGES:
        if any(keyword in rn for rn in role_names):
            return label
    return "👥 Community Member"


def parse_hex_color(raw: str) -> int:
    """Parse a hex color string like '#10B981' or '10B981', defaulting to Emerald."""
    cleaned = raw.strip().lstrip("#")
    if not cleaned:
        return COLOR_EMERALD
    try:
        return int(cleaned, 16)
    except ValueError:
        return COLOR_EMERALD


class EmbedBuilderModal(ui.Modal, title="Send Official TrustBridge Embed"):
    """Interactive Discord modal for composing multi-line official bot embeds."""

    embed_title = ui.TextInput(
        label="Title (Optional)",
        placeholder="e.g. 📢 Official Server Update",
        required=False,
        max_length=256,
    )
    embed_description = ui.TextInput(
        label="Message Content (Markdown Supported)",
        style=discord.TextStyle.paragraph,
        placeholder="Write your full message here. Line breaks and Discord markdown work normally...",
        required=True,
        max_length=4000,
    )
    embed_color = ui.TextInput(
        label="Color HEX (Optional)",
        placeholder="#10B981 (Leave empty for TrustBridge Emerald)",
        required=False,
        max_length=7,
    )
    embed_image = ui.TextInput(
        label="Banner / Image URL (Optional)",
        placeholder="https://...",
        required=False,
        max_length=500,
    )
    embed_footer = ui.TextInput(
        label="Footer Text (Optional)",
        placeholder="TrustBridge Escrow • Official Communication",
        required=False,
        max_length=200,
    )

    def __init__(self, target_channel: discord.TextChannel, ping_text: str | None) -> None:
        super().__init__()
        self.target_channel = target_channel
        self.ping_text = ping_text

    async def on_submit(self, interaction: discord.Interaction) -> None:
        color = parse_hex_color(self.embed_color.value)
        footer = self.embed_footer.value.strip() or "TrustBridge Escrow • Official Communication"
        embed = make_embed(
            title=self.embed_title.value.strip() or None,
            description=self.embed_description.value,
            color=color,
            guild=interaction.guild,
            footer_text=footer,
        )
        img_url = self.embed_image.value.strip()
        if img_url.startswith(("http://", "https://")):
            embed.set_image(url=img_url)

        try:
            sent = await self.target_channel.send(
                content=self.ping_text,
                embed=embed,
                allowed_mentions=discord.AllowedMentions(everyone=True, roles=True, users=True),
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                f"❌ Missing permissions to send messages/embeds in {self.target_channel.mention}.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"✅ Official embed posted in {self.target_channel.mention} ([Jump to message]({sent.jump_url})).",
            ephemeral=True,
        )


class CustomVouchModal(ui.Modal, title="Create & Send TrustBridge Vouch"):
    """Modal for entering manual Middleman, User, and Trade details for a custom vouch."""

    middleman_input = ui.TextInput(
        label="Middleman / Trader (Name, @mention, or ID)",
        placeholder="e.g. phidelio or <@123456789012345678>",
        required=True,
        max_length=100,
    )
    vouched_by_input = ui.TextInput(
        label="Vouched By / Buyer (Name, @mention, or ID)",
        placeholder="e.g. lukas_trades or <@123456789012345678>",
        required=True,
        max_length=100,
    )
    trade_info_input = ui.TextInput(
        label="Deal Value / Trade Info",
        placeholder="e.g. 150 EUR, 2.5 LTC, 0 (Free), or CS2 Knife (~€320)",
        required=True,
        max_length=120,
    )
    comment_input = ui.TextInput(
        label="Trade Comment / Review",
        style=discord.TextStyle.paragraph,
        placeholder="Write the vouch review text...",
        required=True,
        min_length=3,
        max_length=400,
    )
    proof_url_input = ui.TextInput(
        label="Proof Screenshot URL (Optional)",
        placeholder="https://... (leave empty if none)",
        required=False,
        max_length=500,
    )

    def __init__(
        self,
        *,
        target_channel: discord.TextChannel,
        rating: int,
        save_to_db: bool,
        default_middleman: str = "",
        default_voucher: str = "",
    ) -> None:
        super().__init__()
        self.target_channel = target_channel
        self.rating = rating
        self.save_to_db = save_to_db
        if default_middleman:
            self.middleman_input.default = default_middleman
        if default_voucher:
            self.vouched_by_input.default = default_voucher

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await dispatch_custom_vouch(
            interaction=interaction,
            target_channel=self.target_channel,
            middleman_raw=self.middleman_input.value,
            vouched_by_raw=self.vouched_by_input.value,
            trade_info_raw=self.trade_info_input.value,
            comment_raw=self.comment_input.value,
            stars_num=self.rating,
            proof_url=self.proof_url_input.value.strip() or None,
            save_to_db=self.save_to_db,
        )


class VouchDispatcherView(ui.View):
    """Ephemeral secret-console builder for choosing target channel, users, and rating."""

    def __init__(self, default_channel: discord.TextChannel | None = None) -> None:
        super().__init__(timeout=300)
        self.selected_channel: discord.TextChannel | None = default_channel
        self.selected_middleman: discord.Member | discord.User | None = None
        self.selected_voucher: discord.Member | discord.User | None = None
        self.selected_rating: int = 5
        self.save_to_db: bool = True

        ch_kwargs: dict = {
            "placeholder": "1. Select target channel to post vouch...",
            "channel_types": [discord.ChannelType.text],
            "min_values": 1,
            "max_values": 1,
            "row": 0,
        }
        if default_channel:
            ch_kwargs["default_values"] = [default_channel]
        self.channel_select = ui.ChannelSelect(**ch_kwargs)
        self.channel_select.callback = self._on_channel_select
        self.add_item(self.channel_select)

        self.middleman_select = ui.UserSelect(
            placeholder="2. (Optional) Pick Middleman / Trader or leave empty to type",
            min_values=0,
            max_values=1,
            row=1,
        )
        self.middleman_select.callback = self._on_middleman_select
        self.add_item(self.middleman_select)

        self.voucher_select = ui.UserSelect(
            placeholder="3. (Optional) Pick Vouched By user or leave empty to type",
            min_values=0,
            max_values=1,
            row=2,
        )
        self.voucher_select.callback = self._on_voucher_select
        self.add_item(self.voucher_select)

        self.rating_select = ui.Select(
            placeholder="4. Star Rating (Default: 5/5)",
            options=[
                discord.SelectOption(label="⭐⭐⭐⭐⭐ (5/5)", value="5", default=True),
                discord.SelectOption(label="⭐⭐⭐⭐ (4/5)", value="4"),
                discord.SelectOption(label="⭐⭐⭐ (3/5)", value="3"),
                discord.SelectOption(label="⭐⭐ (2/5)", value="2"),
                discord.SelectOption(label="⭐ (1/5)", value="1"),
            ],
            row=3,
        )
        self.rating_select.callback = self._on_rating_select
        self.add_item(self.rating_select)

        self.open_modal_btn = ui.Button(
            label="📝 Fill Trade Info & Send",
            style=discord.ButtonStyle.success,
            row=4,
        )
        self.open_modal_btn.callback = self._on_open_modal
        self.add_item(self.open_modal_btn)

        self.toggle_db_btn = ui.Button(
            label="💾 Save to Stats: ON",
            style=discord.ButtonStyle.secondary,
            row=4,
        )
        self.toggle_db_btn.callback = self._on_toggle_db
        self.add_item(self.toggle_db_btn)

    def status_text(self) -> str:
        ch_label = self.selected_channel.mention if self.selected_channel else "*None selected*"
        mm_label = self.selected_middleman.mention if self.selected_middleman else "*Type manually in form*"
        vr_label = self.selected_voucher.mention if self.selected_voucher else "*Type manually in form*"
        db_label = "ON (counts in `/profile` & `#ID`)" if self.save_to_db else "OFF (visual embed only)"
        return (
            "**🛡️ TrustBridge Custom Vouch Dispatcher**\n"
            f"• **Target Channel:** {ch_label}\n"
            f"• **Middleman / Trader:** {mm_label}\n"
            f"• **Vouched By:** {vr_label}\n"
            f"• **Rating:** {'⭐' * self.selected_rating} ({self.selected_rating}/5)\n"
            f"• **Save to DB:** {db_label}"
        )

    async def _on_channel_select(self, interaction: discord.Interaction) -> None:
        if interaction.guild and self.channel_select.values:
            resolved = interaction.guild.get_channel(self.channel_select.values[0].id)
            if isinstance(resolved, discord.TextChannel):
                self.selected_channel = resolved
        await interaction.response.edit_message(content=self.status_text(), view=self)

    async def _on_middleman_select(self, interaction: discord.Interaction) -> None:
        self.selected_middleman = self.middleman_select.values[0] if self.middleman_select.values else None
        await interaction.response.edit_message(content=self.status_text(), view=self)

    async def _on_voucher_select(self, interaction: discord.Interaction) -> None:
        self.selected_voucher = self.voucher_select.values[0] if self.voucher_select.values else None
        await interaction.response.edit_message(content=self.status_text(), view=self)

    async def _on_rating_select(self, interaction: discord.Interaction) -> None:
        if self.rating_select.values:
            self.selected_rating = int(self.rating_select.values[0])
            for opt in self.rating_select.options:
                opt.default = opt.value == str(self.selected_rating)
        await interaction.response.edit_message(content=self.status_text(), view=self)

    async def _on_toggle_db(self, interaction: discord.Interaction) -> None:
        self.save_to_db = not self.save_to_db
        self.toggle_db_btn.label = f"💾 Save to Stats: {'ON' if self.save_to_db else 'OFF'}"
        await interaction.response.edit_message(content=self.status_text(), view=self)

    async def _on_open_modal(self, interaction: discord.Interaction) -> None:
        if not self.selected_channel:
            await interaction.response.send_message(
                "❌ Please select a target channel first.",
                ephemeral=True,
            )
            return

        default_mm = f"<@{self.selected_middleman.id}>" if self.selected_middleman else ""
        default_vr = f"<@{self.selected_voucher.id}>" if self.selected_voucher else ""
        await interaction.response.send_modal(
            CustomVouchModal(
                target_channel=self.selected_channel,
                rating=self.selected_rating,
                save_to_db=self.save_to_db,
                default_middleman=default_mm,
                default_voucher=default_vr,
            )
        )


class VouchConsoleView(ui.View):
    """Persistent secret-channel console panel button for dispatching custom vouches."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @ui.button(
        label="➕ Create & Send Vouch",
        style=discord.ButtonStyle.success,
        custom_id="tb:vouch_console_create",
    )
    async def create_vouch_btn(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if not await require_owner(interaction):
            return

        settings = db.get_settings(interaction.guild.id)
        default_ch_id = settings["vouch_channel_id"]
        default_ch = interaction.guild.get_channel(default_ch_id) if default_ch_id else None
        if not isinstance(default_ch, discord.TextChannel):
            default_ch = None

        view = VouchDispatcherView(default_channel=default_ch)
        await interaction.response.send_message(content=view.status_text(), view=view, ephemeral=True)


class TicketVouchModal(ui.Modal, title="Submit Verified Trade Vouch"):
    """Modal opened from the 'Leave Verified Vouch' button inside an unlocked ticket."""

    target_input = ui.TextInput(
        label="Middleman / Trader (@mention, ID, or name)",
        placeholder="e.g. @phidelio or 123456789012345678",
        required=True,
        max_length=100,
    )
    trade_info_input = ui.TextInput(
        label="Deal Value (e.g. 150 EUR, 2.5 LTC, 0 = Free)",
        placeholder="e.g. 150 EUR",
        required=True,
        max_length=120,
    )
    rating_input = ui.TextInput(
        label="Star Rating (1 to 5)",
        default="5",
        required=True,
        max_length=1,
    )
    comment_input = ui.TextInput(
        label="Trade Review / Comment",
        style=discord.TextStyle.paragraph,
        placeholder="How did the trade go?",
        required=True,
        min_length=3,
        max_length=400,
    )

    def __init__(self, default_target: str = "") -> None:
        super().__init__()
        if default_target:
            self.target_input.default = default_target

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("This can only be used inside a server.", ephemeral=True)
            return

        try:
            stars_num = int(self.rating_input.value.strip())
        except ValueError:
            stars_num = 0
        if stars_num < 1 or stars_num > 5:
            await interaction.response.send_message("❌ Rating must be a number from `1` to `5`.", ephemeral=True)
            return

        target_id, _, _, _ = await resolve_person(interaction.guild, self.target_input.value)
        target_member = interaction.guild.get_member(target_id) if target_id > 0 else None
        if not target_member and target_id > 0:
            try:
                target_member = await interaction.guild.fetch_member(target_id)
            except (discord.NotFound, discord.HTTPException):
                target_member = None

        if not isinstance(target_member, discord.Member):
            await interaction.response.send_message(
                "❌ Could not find that Middleman / Trader on this server. Use their `@mention` or Discord ID.",
                ephemeral=True,
            )
            return

        amount, currency, deal_display, deal_text = parse_trade_info(self.trade_info_input.value)
        await submit_verified_vouch(
            interaction=interaction,
            target=target_member,
            amount=amount,
            currency=currency,
            deal_display=deal_display,
            deal_text=deal_text,
            stars_num=stars_num,
            comment=self.comment_input.value,
        )


class TicketUnlockView(ui.View):
    """Persistent button posted inside a completed ticket so participants can leave 1 vouch."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @ui.button(
        label="⭐ Leave Verified Vouch",
        style=discord.ButtonStyle.success,
        custom_id="tb:ticket_leave_vouch",
    )
    async def leave_vouch_btn(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not interaction.channel:
            await interaction.response.send_message("This button can only be used inside a server ticket.", ephemeral=True)
            return

        settings = db.get_settings(interaction.guild.id)
        gate_error = validate_vouch_gate(interaction, settings)
        if gate_error:
            await interaction.response.send_message(gate_error, ephemeral=True)
            return

        min_days = settings["min_account_age_days"]
        account_age_days = (datetime.now(timezone.utc) - interaction.user.created_at).days
        if account_age_days < min_days:
            await interaction.response.send_message(
                f"❌ Anti-spam protection: Your Discord account must be at least **{min_days} days** old to leave a vouch.",
                ephemeral=True,
            )
            return

        unlock = db.get_ticket_unlock(interaction.guild.id, interaction.channel.id)
        default_target = ""
        if unlock and unlock.get("default_target_id") and unlock["default_target_id"] != interaction.user.id:
            default_target = f"<@{unlock['default_target_id']}>"

        await interaction.response.send_modal(TicketVouchModal(default_target=default_target))


def _clean_role_text(name: str) -> str:
    """Normalize a Discord role name by stripping symbols/emojis and collapsing spaces."""
    cleaned = re.sub(r"[^a-z0-9\s/&-]+", " ", name.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def resolve_bump_ping_roles(guild: discord.Guild, reminder_cfg: dict | None = None) -> list[discord.Role]:
    """Resolve the @Owner, @Executive, @Senior Moderator, and @Moderator roles for bump pings."""
    if reminder_cfg and reminder_cfg.get("role_ids"):
        custom_roles: list[discord.Role] = []
        for raw_id in str(reminder_cfg["role_ids"]).split(","):
            raw_id = raw_id.strip()
            if raw_id.isdigit():
                role = guild.get_role(int(raw_id))
                if role and role not in custom_roles and not role.is_default():
                    custom_roles.append(role)
        if custom_roles:
            return custom_roles

    matched: list[discord.Role] = []
    seen_ids: set[int] = set()

    def _add(role: discord.Role | None) -> None:
        if role and role.id not in seen_ids and not role.is_default():
            seen_ids.add(role.id)
            matched.append(role)

    normalized = [(r, _clean_role_text(r.name)) for r in guild.roles if not r.is_default()]
    settings = db.get_settings(guild.id)

    # 1) @Owner (prefer exact configured owner role or role name containing 'owner')
    if settings.get("owner_role_id"):
        _add(guild.get_role(settings["owner_role_id"]))
    for role, cname in normalized:
        if re.search(r"\bowner\b", cname):
            _add(role)

    # 2) @Executive
    for role, cname in normalized:
        if "executive" in cname:
            _add(role)

    # 3) @Senior Moderator
    for role, cname in normalized:
        if "senior moderator" in cname or "senior mod" in cname:
            _add(role)

    # 4) @Moderator (excluding senior moderator so both match cleanly without duplicate filtering issues)
    for role, cname in normalized:
        if re.search(r"\bmoderator\b", cname) and "senior" not in cname:
            _add(role)

    return matched


def _extract_disboard_text(message: discord.Message) -> str:
    """Gather readable text from a Disboard bot message and its embeds."""
    parts = [message.content or ""]
    for emb in message.embeds:
        if emb.title:
            parts.append(emb.title)
        if emb.description:
            parts.append(emb.description)
        for field in emb.fields:
            if field.name:
                parts.append(field.name)
            if field.value:
                parts.append(field.value)
    return " ".join(parts).lower().strip()


async def get_bump_notification_channel(guild: discord.Guild) -> discord.TextChannel | None:
    """Return the fixed staff channel used for all Disboard bump notifications."""
    channel = guild.get_channel(BUMP_NOTIFICATION_CHANNEL_ID)
    if channel is None:
        try:
            channel = await guild.fetch_channel(BUMP_NOTIFICATION_CHANNEL_ID)
        except (discord.Forbidden, discord.HTTPException):
            return None
    if isinstance(channel, discord.TextChannel) and channel.guild.id == guild.id:
        return channel
    return None


class TrustBridgeBot(commands.Bot):
    """Custom Discord bot powering TrustBridge Escrow vouches and communications."""

    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = os.getenv("TB_NO_MSG_INTENT", "") != "1"
        intents.members = os.getenv("TB_NO_MEMBERS_INTENT", "") != "1"
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.last_stats_sync: dict[int, float] = {}
        self.pending_stats_tasks: dict[int, asyncio.Task] = {}
        self.telegram_monitor: TelegramMonitor | None = None

    async def setup_hook(self) -> None:
        db.init_db()
        self.telegram_monitor = TelegramMonitor.from_env(self, Path(__file__).parent)
        self.add_view(VouchConsoleView())
        self.add_view(TicketUnlockView())
        await self.tree.sync()

    async def on_ready(self) -> None:
        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name="TrustBridge Escrow | /vouch",
        )
        await self.change_presence(status=discord.Status.online, activity=activity)
        if not self.stats_refresh_loop.is_running():
            self.stats_refresh_loop.start()
        if not self.bump_reminder_loop.is_running():
            self.bump_reminder_loop.start()
        if self.telegram_monitor:
            await self.telegram_monitor.start()
        print(f"Logged in as {self.user} (ID: {self.user.id}) — {len(self.guilds)} server(s)")

    async def close(self) -> None:
        if self.telegram_monitor:
            await self.telegram_monitor.stop()
        await super().close()

    async def on_message(self, message: discord.Message) -> None:
        if message.guild and message.author.id == DISBOARD_BOT_ID:
            await self._handle_disboard_message(message)
        if self.telegram_monitor:
            await self.telegram_monitor.handle_message(message)
        await self.process_commands(message)

    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        if self.telegram_monitor:
            await self.telegram_monitor.handle_ticket_channel(channel)

    async def on_thread_create(self, thread: discord.Thread) -> None:
        if self.telegram_monitor:
            await self.telegram_monitor.handle_ticket_channel(thread)

    async def on_member_join(self, member: discord.Member) -> None:
        if self.telegram_monitor:
            await self.telegram_monitor.handle_member(member, joined=True)

    async def on_member_remove(self, member: discord.Member) -> None:
        if self.telegram_monitor:
            await self.telegram_monitor.handle_member(member, joined=False)

    async def _handle_disboard_message(self, message: discord.Message) -> None:
        guild = message.guild
        if not guild:
            return
        cfg = db.get_bump_reminder(guild.id)
        if cfg and not cfg.get("enabled", 1):
            return

        now_ts = int(time.time())
        text_blob = _extract_disboard_text(message)
        meta = getattr(message, "interaction_metadata", None)
        bumper_id = meta.user.id if meta and getattr(meta, "user", None) else None

        is_success = False
        wait_minutes: int | None = None

        if text_blob:
            if "bump done" in text_blob or "bumped" in text_blob or ":thumbsup:" in text_blob or "👍" in text_blob:
                is_success = True
            elif "please wait" in text_blob or "until the server can be bumped" in text_blob:
                m = BUMP_WAIT_MINUTES_RE.search(text_blob)
                if m:
                    wait_minutes = max(1, min(120, int(m.group(1))))
        elif meta and getattr(meta, "type", None) == discord.InteractionType.application_command:
            # Fallback if Message Content Intent is disabled and embed text is empty
            is_success = True

        if is_success:
            next_ts = now_ts + DISBOARD_COOLDOWN_SEC
            updated_cfg = db.record_bump_event(
                guild.id,
                message.channel.id,
                next_bump_at=next_ts,
                bumped_at=now_ts,
                user_id=bumper_id,
            )
            roles = resolve_bump_ping_roles(guild, updated_cfg)
            roles_label = " ".join(r.name for r in roles) if roles else "Staff"
            target_channel = await get_bump_notification_channel(guild)
            try:
                if target_channel:
                    await target_channel.send(
                        f"✅ **Disboard bump recorded!** Next reminder <t:{next_ts}:R> "
                        f"(will ping **{roles_label}**)."
                    )
            except (discord.Forbidden, discord.HTTPException):
                pass
        elif wait_minutes is not None and (not cfg or cfg.get("reminded", 1) == 1):
            next_ts = now_ts + wait_minutes * 60
            db.record_bump_event(
                guild.id,
                message.channel.id,
                next_bump_at=next_ts,
            )

    @tasks.loop(minutes=10)
    async def stats_refresh_loop(self) -> None:
        for guild in self.guilds:
            await update_guild_stats_channels(guild)

    @stats_refresh_loop.before_loop
    async def _before_stats_loop(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(seconds=30)
    async def bump_reminder_loop(self) -> None:
        now_ts = int(time.time())
        for row in db.get_due_bump_reminders(now_ts):
            guild_id = row["guild_id"]
            guild = self.get_guild(guild_id)
            if not guild:
                print(
                    f"Disboard bump reminder not sent: guild {guild_id} is unavailable.",
                    file=sys.stderr,
                )
                continue
            channel = await get_bump_notification_channel(guild)
            if channel is None:
                print(
                    f"Disboard bump reminder not sent: staff channel {BUMP_NOTIFICATION_CHANNEL_ID} "
                    f"is unavailable in guild {guild_id}.",
                    file=sys.stderr,
                )
                continue
            roles = resolve_bump_ping_roles(guild, row)
            mentions = " ".join(r.mention for r in roles) if roles else "@here"
            embed = make_embed(
                title="⏰ Disboard Bump Ready!",
                description=(
                    "The 2-hour Disboard cooldown has expired.\n"
                    "Run **`/bump`** in this channel to keep **Trust Bridge** at the top of Disboard!"
                ),
                color=COLOR_EMERALD,
                guild=guild,
                footer_text="TrustBridge Auto Bump Reminder",
            )
            try:
                await channel.send(
                    content=mentions,
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(
                        roles=True,
                        everyone=not roles,
                        users=False,
                    ),
                )
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(
                    f"Disboard bump reminder send failed in channel {channel.id} "
                    f"for guild {guild_id}: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
            else:
                db.mark_bump_reminded(guild_id)

    @bump_reminder_loop.before_loop
    async def _before_bump_loop(self) -> None:
        await self.wait_until_ready()


bot = TrustBridgeBot()


@bot.tree.command(name="vouch", description="Leave a verified vouch for a Middleman or Trader.")
@app_commands.describe(
    user="The Middleman or Trader you completed a deal with",
    amount="Total deal value (enter 0 if non-monetary or free trade)",
    currency="Currency or asset used in the deal",
    comment="Brief review of your trade experience",
    rating="Star rating from 1 to 5 (defaults to 5 stars)",
    proof="Optional screenshot proof of the completed deal or transaction",
)
@app_commands.choices(currency=CURRENCY_CHOICES, rating=RATING_CHOICES)
async def vouch_cmd(
    interaction: discord.Interaction,
    user: discord.Member,
    amount: app_commands.Range[float, 0.0, 1_000_000.0],
    currency: app_commands.Choice[str],
    comment: app_commands.Range[str, 3, 400],
    rating: app_commands.Choice[int] | None = None,
    proof: discord.Attachment | None = None,
) -> None:
    proof_url = None
    if proof:
        if not proof.content_type or not proof.content_type.startswith("image/"):
            await interaction.response.send_message("❌ The `proof` attachment must be an image file.", ephemeral=True)
            return
        proof_url = proof.url

    stars_num = rating.value if rating else 5
    deal_display = format_amount(float(amount), currency.value) if amount > 0 else "Free / Non-Monetary"
    await submit_verified_vouch(
        interaction=interaction,
        target=user,
        amount=float(amount),
        currency=currency.value,
        deal_display=deal_display,
        deal_text=None,
        stars_num=stars_num,
        comment=comment,
        proof_url=proof_url,
    )


@bot.tree.command(
    name="unlock-vouch",
    description="[Middleman] Unlock vouching in this ticket after a completed trade.",
)
@app_commands.describe(middleman="Middleman / Trader to pre-fill for the vouch button (defaults to you)")
async def unlock_vouch_cmd(
    interaction: discord.Interaction,
    middleman: discord.Member | None = None,
) -> None:
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return

    if not is_middleman_or_owner(interaction.guild, interaction.user):
        await interaction.response.send_message(
            "❌ Only an **Official Middleman** or the **Owner** can unlock vouches for a trade ticket.",
            ephemeral=True,
        )
        return

    settings = db.get_settings(interaction.guild.id)
    if not is_ticket_channel(interaction.channel, settings):
        await interaction.response.send_message(
            "❌ Run `/unlock-vouch` inside an active **Escrow Ticket** channel.",
            ephemeral=True,
        )
        return

    default_target = middleman or interaction.user
    db.unlock_ticket(interaction.guild.id, interaction.channel.id, interaction.user.id, default_target.id)

    embed = make_embed(
        title="✅ Trade Completed — Vouching Unlocked",
        description=(
            f"Verified by {interaction.user.mention}.\n"
            f"Deal participants may now leave **1 verified vouch** each for this trade.\n\n"
            "• Click **⭐ Leave Verified Vouch** below for a quick form, or\n"
            "• Use `/vouch` here if you want to attach a screenshot `proof`."
        ),
        color=COLOR_EMERALD,
        guild=interaction.guild,
        footer_text="TrustBridge Escrow • 1 vouch per user per ticket",
    )
    await interaction.response.send_message(embed=embed, view=TicketUnlockView())


@bot.tree.command(name="profile", description="View verified reputation and vouch stats for a Middleman or Trader.")
@app_commands.describe(user="Member whose reputation profile to view (defaults to you)")
async def profile_cmd(interaction: discord.Interaction, user: discord.Member | None = None) -> None:
    if not interaction.guild:
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return
    if not await check_commands_channel(interaction, allow_tickets=True):
        return

    target = user or interaction.user
    if not isinstance(target, discord.Member):
        await interaction.response.send_message("Could not resolve server member.", ephemeral=True)
        return

    stats = db.get_user_stats(interaction.guild.id, target.id)
    badge = resolve_badge(target)

    if stats["currencies"]:
        volume_lines = "\n".join(f"• **{format_amount(amt, cur)}**" for cur, amt in stats["currencies"])
    else:
        volume_lines = "No recorded volume yet"

    embed = make_embed(
        title=f"📊 TrustBridge Reputation — {target.display_name}",
        color=COLOR_EMERALD if stats["total_vouches"] > 0 else COLOR_DARK,
        guild=interaction.guild,
    )
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="Official Rank", value=badge, inline=True)
    embed.add_field(name="Verified Vouches", value=f"**{stats['total_vouches']}**", inline=True)
    embed.add_field(
        name="Average Rating",
        value=f"**{stats['avg_rating']:.2f} / 5.00** ⭐" if stats["total_vouches"] else "N/A",
        inline=True,
    )
    embed.add_field(name="Recorded Volume", value=volume_lines, inline=False)

    if stats["recent"]:
        recent_lines = []
        for r in stats["recent"]:
            if r["amount"] > 0:
                val = format_amount(r["amount"], r["currency"])
            elif r.get("deal_text"):
                val = r["deal_text"]
            else:
                val = "Free"
            snippet = r["comment"][:60] + ("..." if len(r["comment"]) > 60 else "")
            voucher_label = f"<@{r['voucher_id']}>" if r["voucher_id"] > 0 else f"**{r.get('voucher_name') or 'Unknown'}**"
            recent_lines.append(f"`#{r['id']}` **{val}** — \"{snippet}\" ({voucher_label})")
        embed.add_field(name="Recent Vouches", value="\n".join(recent_lines), inline=False)

    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="leaderboard", description="Display the top Middlemen and Traders on TrustBridge.")
async def leaderboard_cmd(interaction: discord.Interaction) -> None:
    if not interaction.guild:
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return
    if not await check_commands_channel(interaction, allow_tickets=False):
        return

    rows = db.get_leaderboard(interaction.guild.id, limit=10)
    if not rows:
        await interaction.response.send_message("No verified vouches have been recorded yet.", ephemeral=True)
        return

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = []
    for idx, row in enumerate(rows, start=1):
        prefix = medals.get(idx, f"**#{idx}**")
        lines.append(
            f"{prefix} <@{row['target_id']}> — **{row['total_vouches']}** vouches "
            f"(⭐ {row['avg_rating']:.2f} | Vol: **{row['total_amount']:,.0f}**)"
        )

    embed = make_embed(
        title="🏆 TrustBridge Top Reputation Leaderboard",
        description="\n".join(lines),
        color=COLOR_GOLD,
        guild=interaction.guild,
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="verify-mm", description="Verify whether a user or Discord ID is an Official TrustBridge Middleman.")
@app_commands.describe(user_or_id="Select/enter @mention, Discord User ID, or username to verify")
async def verify_mm_cmd(interaction: discord.Interaction, user_or_id: str) -> None:
    if not interaction.guild:
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return
    if not await check_commands_channel(interaction, allow_tickets=True):
        return

    uid, _, clean_name, avatar_url = await resolve_person(interaction.guild, user_or_id)
    member: discord.Member | None = None
    if uid > 0:
        member = interaction.guild.get_member(uid)
        if not member:
            try:
                member = await interaction.guild.fetch_member(uid)
            except (discord.NotFound, discord.HTTPException):
                member = None

    if member and is_official_middleman(interaction.guild, member):
        stats = db.get_user_stats(interaction.guild.id, member.id)
        mm_profile = db.get_mm_profile(interaction.guild.id, member.id)
        badge = resolve_badge(member)
        collateral = (mm_profile or {}).get("collateral") or "Verified Staff Reserve"
        methods = (mm_profile or {}).get("payment_methods") or "LTC, USDT, SOL, BTC"

        embed = make_embed(
            title="🛡️ VERIFIED OFFICIAL TRUSTBRIDGE MIDDLEMAN",
            description=(
                f"{member.mention} (`{member.name}`) is an **Official TrustBridge Staff Member**.\n"
                "⚠️ Always confirm trades inside a server ticket — real staff **NEVER** DM first!"
            ),
            color=COLOR_EMERALD,
            guild=interaction.guild,
            footer_text="TrustBridge Staff Verification • Safe to trade inside ticket",
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Discord ID", value=f"`{member.id}`", inline=True)
        embed.add_field(name="Official Rank", value=badge, inline=True)
        embed.add_field(
            name="Vouches & Rating",
            value=f"**{stats['total_vouches']}** (⭐ {stats['avg_rating']:.2f})" if stats["total_vouches"] else "**0** vouches",
            inline=True,
        )
        embed.add_field(name="Security Collateral", value=f"**{collateral}**", inline=True)
        embed.add_field(name="Supported Methods", value=methods, inline=True)
        if mm_profile and mm_profile.get("notes"):
            embed.add_field(name="Staff Notes", value=mm_profile["notes"], inline=False)
        await interaction.response.send_message(embed=embed)
        return

    target_label = f"<@{uid}> (`{uid}`)" if uid > 0 else f"`{clean_name}`"
    embed = make_embed(
        title="🚨 WARNING: NOT AN OFFICIAL MIDDLEMAN",
        description=(
            f"{target_label} is **NOT** a verified TrustBridge Middleman or Staff Member!\n\n"
            "❌ **Do NOT send money, crypto, or account details to this person as an escrow agent.**\n"
            "• Check `#official-middlemen` for our verified roster.\n"
            "• Report impersonators immediately in `#support-tickets`."
        ),
        color=COLOR_ERROR,
        guild=interaction.guild,
        footer_text="TrustBridge Anti-Impersonation Shield",
    )
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="check-user", description="Inspect a member's account age, trade history, and risk profile.")
@app_commands.describe(user="Member to inspect (defaults to you)")
async def check_user_cmd(interaction: discord.Interaction, user: discord.Member | None = None) -> None:
    if not interaction.guild:
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return
    if not await check_commands_channel(interaction, allow_tickets=True):
        return

    target = user or interaction.user
    if not isinstance(target, discord.Member):
        await interaction.response.send_message("Could not resolve server member.", ephemeral=True)
        return

    now = datetime.now(timezone.utc)
    acct_days = (now - target.created_at).days
    joined_days = (now - target.joined_at).days if target.joined_at else 0
    created_ts = int(target.created_at.timestamp())
    joined_ts = int(target.joined_at.timestamp()) if target.joined_at else 0

    settings = db.get_settings(interaction.guild.id)
    min_days = settings["min_account_age_days"]
    stats = db.get_user_stats(interaction.guild.id, target.id)
    trades = db.get_user_trade_count(interaction.guild.id, target.id)
    badge = resolve_badge(target)

    if trades >= VIP_TRADER_THRESHOLD:
        tier = f"🏆 VIP Trader ({trades} trades)"
    elif trades >= VERIFIED_TRADER_THRESHOLD:
        tier = f"⭐ Verified Trader ({trades} trade{'s' if trades != 1 else ''})"
    else:
        tier = "🆕 New Trader (0 recorded trades)"

    if acct_days < min_days:
        risk_label = f"🔴 High Caution — Account younger than {min_days} days ({acct_days}d)"
        color = COLOR_ERROR
    elif trades == 0:
        risk_label = "🟡 Unverified History — Always use an Official Middleman"
        color = COLOR_GOLD
    else:
        risk_label = "🟢 Established TrustBridge History"
        color = COLOR_EMERALD

    embed = make_embed(
        title=f"🔍 User Trust Check — {target.display_name}",
        color=color,
        guild=interaction.guild,
        footer_text=f"User ID: {target.id}",
    )
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="User", value=f"{target.mention}\n`{target.name}`", inline=True)
    embed.add_field(name="Rank / Tier", value=f"{badge}\n{tier}", inline=True)
    embed.add_field(name="Risk Assessment", value=risk_label, inline=False)
    embed.add_field(
        name="Account Created",
        value=f"<t:{created_ts}:D> (<t:{created_ts}:R> • `{acct_days}d`)",
        inline=True,
    )
    embed.add_field(
        name="Joined Server",
        value=f"<t:{joined_ts}:D> (<t:{joined_ts}:R> • `{joined_days}d`)" if joined_ts else "Unknown",
        inline=True,
    )
    embed.add_field(
        name="Vouches Received",
        value=f"**{stats['total_vouches']}** (⭐ {stats['avg_rating']:.2f})" if stats["total_vouches"] else "**0**",
        inline=True,
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="fee-calc", description="Calculate the official TrustBridge Escrow fee for a trade amount.")
@app_commands.describe(amount="Total deal value in EUR (or equivalent)")
async def fee_calc_cmd(
    interaction: discord.Interaction,
    amount: app_commands.Range[float, 0.0, 1_000_000.0],
) -> None:
    if not interaction.guild:
        await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
        return
    if not await check_commands_channel(interaction, allow_tickets=True):
        return

    fee, tier_label = calculate_escrow_fee(float(amount))
    split_fee = round(fee / 2, 2)
    net_seller = max(0.0, round(float(amount) - fee, 2))

    embed = make_embed(
        title="💎 TrustBridge Escrow Fee Calculator",
        color=COLOR_EMERALD,
        guild=interaction.guild,
        footer_text="TrustBridge Escrow • Network/gas fees paid by receiver",
    )
    embed.add_field(name="Deal Value", value=f"**€{amount:,.2f}**", inline=True)
    embed.add_field(name="Applied Tier", value=tier_label, inline=True)
    embed.add_field(name="Escrow Fee", value=f"**€{fee:,.2f}**", inline=True)
    embed.add_field(name="50/50 Split", value=f"€{split_fee:,.2f} each", inline=True)
    embed.add_field(name="Seller Receives (if deducted)", value=f"€{net_seller:,.2f}", inline=True)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="say", description="[Owner] Send a plain text message as the TrustBridge bot.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    message="Text to send (use \\n for a new line)",
    channel="Target channel (defaults to the current channel)",
    reply_to_id="Optional message ID to reply to inside that channel",
)
async def say_cmd(
    interaction: discord.Interaction,
    message: str,
    channel: discord.TextChannel | None = None,
    reply_to_id: str | None = None,
) -> None:
    if not await require_owner(interaction):
        return

    if not isinstance(interaction.channel, discord.TextChannel) and channel is None:
        await interaction.response.send_message("Please select a valid text channel.", ephemeral=True)
        return

    target = channel or interaction.channel
    formatted = message.replace("\\n", "\n")

    reference = None
    if reply_to_id:
        try:
            ref_msg = await target.fetch_message(int(reply_to_id.strip()))
            reference = ref_msg
        except (ValueError, discord.NotFound, discord.HTTPException):
            await interaction.response.send_message("❌ Could not find the message ID to reply to.", ephemeral=True)
            return

    try:
        sent = await target.send(content=formatted, reference=reference)
    except discord.Forbidden:
        await interaction.response.send_message(f"❌ Missing permissions to post in {target.mention}.", ephemeral=True)
        return

    await interaction.response.send_message(
        f"✅ Message sent to {target.mention} ([View]({sent.jump_url})).",
        ephemeral=True,
    )


@bot.tree.command(name="embed", description="[Owner] Compose and send a rich official embed message as the bot.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    channel="Channel where the embed will be posted (defaults to current channel)",
    ping="Optional ping to include above the embed",
)
@app_commands.choices(
    ping=[
        app_commands.Choice(name="No ping", value="none"),
        app_commands.Choice(name="@everyone", value="@everyone"),
        app_commands.Choice(name="@here", value="@here"),
    ]
)
async def embed_cmd(
    interaction: discord.Interaction,
    channel: discord.TextChannel | None = None,
    ping: app_commands.Choice[str] | None = None,
) -> None:
    if not await require_owner(interaction):
        return

    target = channel or interaction.channel
    if not isinstance(target, discord.TextChannel):
        await interaction.response.send_message("Please select a valid text channel.", ephemeral=True)
        return

    ping_text = None if (not ping or ping.value == "none") else ping.value
    await interaction.response.send_modal(EmbedBuilderModal(target_channel=target, ping_text=ping_text))


@bot.tree.command(
    name="vouch-console",
    description="[Owner] Post the persistent Secret Vouch Console panel in this private channel.",
)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(channel="Secret owner channel for the console panel (defaults to current channel)")
async def vouch_console_cmd(
    interaction: discord.Interaction,
    channel: discord.TextChannel | None = None,
) -> None:
    if not await require_owner(interaction):
        return

    target = channel or interaction.channel
    if not isinstance(target, discord.TextChannel):
        await interaction.response.send_message("Please select a valid text channel.", ephemeral=True)
        return

    console_embed = make_embed(
        title="🎛️ TrustBridge Secret Vouch Console",
        description=(
            "Use this private Owner console to create and dispatch verified-style vouches "
            "into **any** channel on the server.\n\n"
            "• Click **➕ Create & Send Vouch** below to pick a target channel and fill in user, "
            "middleman, trade value, rating, and comment.\n"
            "• Need to attach a screenshot file from your device? Use `/custom-vouch`."
        ),
        color=COLOR_DARK,
        guild=interaction.guild,
        footer_text="TrustBridge Owner Console • Keep this channel private",
    )

    try:
        sent = await target.send(embed=console_embed, view=VouchConsoleView())
    except discord.Forbidden:
        await interaction.response.send_message(
            f"❌ Missing permissions to post in {target.mention}.",
            ephemeral=True,
        )
        return

    is_public = target.permissions_for(interaction.guild.default_role).view_channel
    privacy_warning = (
        "\n⚠️ **Warning:** `@everyone` currently has `View Channel` permission here! "
        "Make sure to restrict this channel to Owner only."
        if is_public
        else ""
    )
    await interaction.response.send_message(
        f"✅ Vouch Console posted in {target.mention} ([Jump to panel]({sent.jump_url})).{privacy_warning}",
        ephemeral=True,
    )


@bot.tree.command(
    name="custom-vouch",
    description="[Owner] Manually create & send an official vouch embed to any channel.",
)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    channel="Target channel where the vouch will be posted",
    middleman="Middleman / Trader (name, @mention, or Discord User ID)",
    vouched_by="User who left the vouch (name, @mention, or Discord User ID)",
    trade_info="Deal value or trade info (e.g. 150 EUR, 2.5 LTC, 0 for Free, or CS2 Knife)",
    comment="Trade review / comment text",
    rating="Star rating from 1 to 5 (defaults to 5 stars)",
    proof="Optional screenshot file attachment",
    proof_url="Optional screenshot image URL (used if no file is attached)",
    save_to_db="Save to database for #ID, /profile, and /leaderboard (default: True)",
    total_vouches="Optional custom Total Vouches number override",
)
@app_commands.choices(rating=RATING_CHOICES)
async def custom_vouch_cmd(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    middleman: app_commands.Range[str, 1, 100],
    vouched_by: app_commands.Range[str, 1, 100],
    trade_info: app_commands.Range[str, 1, 120],
    comment: app_commands.Range[str, 3, 400],
    rating: app_commands.Choice[int] | None = None,
    proof: discord.Attachment | None = None,
    proof_url: str | None = None,
    save_to_db: bool = True,
    total_vouches: app_commands.Range[int, 1, 100_000] | None = None,
) -> None:
    if not await require_owner(interaction):
        return

    resolved_proof_url = proof_url.strip() if proof_url else None
    if proof:
        if not proof.content_type or not proof.content_type.startswith("image/"):
            await interaction.response.send_message("❌ The `proof` attachment must be an image file.", ephemeral=True)
            return
        resolved_proof_url = proof.url

    await dispatch_custom_vouch(
        interaction=interaction,
        target_channel=channel,
        middleman_raw=middleman,
        vouched_by_raw=vouched_by,
        trade_info_raw=trade_info,
        comment_raw=comment,
        stars_num=rating.value if rating else 5,
        proof_url=resolved_proof_url,
        save_to_db=save_to_db,
        total_vouches_override=total_vouches,
    )


@bot.tree.command(name="set-owner-role", description="[Server Owner] Set the exclusive Owner role for bot admin commands.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(role="Your Owner / Founder role (leave empty to restrict strictly to Discord Server Owner)")
async def set_owner_role_cmd(
    interaction: discord.Interaction,
    role: discord.Role | None = None,
) -> None:
    if not interaction.guild:
        return
    if interaction.user.id != interaction.guild.owner_id:
        await interaction.response.send_message(
            "❌ Only the **Discord Server Owner** can change the Owner role setting.",
            ephemeral=True,
        )
        return
    db.set_owner_role(interaction.guild.id, role.id if role else None)
    if role:
        await interaction.response.send_message(
            f"✅ Owner-only commands are now restricted to the Server Owner and {role.mention}.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "✅ Owner role cleared — Owner-only commands now work strictly for the Discord Server Owner only.",
            ephemeral=True,
        )


@bot.tree.command(name="set-middleman-role", description="[Owner] Set the Middleman role allowed to run /unlock-vouch.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(role="Select Official Middleman role (leave empty to auto-match roles containing 'middleman')")
async def set_middleman_role_cmd(
    interaction: discord.Interaction,
    role: discord.Role | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_middleman_role(interaction.guild.id, role.id if role else None)
    if role:
        await interaction.response.send_message(
            f"✅ {role.mention} members can now run `/unlock-vouch` inside trade tickets.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "✅ Middleman role cleared — any role containing `middleman` (plus Owner) can unlock tickets.",
            ephemeral=True,
        )


@bot.tree.command(name="set-ticket-category", description="[Owner] Set the Discord category where trade tickets are created.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(category="Select the Ticket Tool active tickets category (leave empty to match ticket- names)")
async def set_ticket_category_cmd(
    interaction: discord.Interaction,
    category: discord.CategoryChannel | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_ticket_category(interaction.guild.id, category.id if category else None)
    if category:
        await interaction.response.send_message(
            f"✅ Ticket-gated vouches are now bound to category **{category.name}**.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "✅ Ticket category cleared — bot will detect channels starting with `ticket-`, `escrow-`, or `mm-`.",
            ephemeral=True,
        )


@bot.tree.command(name="set-vouch-mode", description="[Owner] Control where and when members are allowed to use /vouch.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(mode="Choose how strict vouching should be")
@app_commands.choices(
    mode=[
        app_commands.Choice(name="Strict: Ticket + Middleman /unlock-vouch (Recommended)", value="strict"),
        app_commands.Choice(name="Ticket Only: Any ticket channel (1 vouch/user/ticket)", value="ticket_only"),
        app_commands.Choice(name="Anywhere: Allow /vouch in any channel", value="anywhere"),
    ]
)
async def set_vouch_mode_cmd(
    interaction: discord.Interaction,
    mode: app_commands.Choice[str],
) -> None:
    if not await require_owner(interaction):
        return
    db.set_vouch_mode(interaction.guild.id, mode.value)
    await interaction.response.send_message(
        f"✅ Vouch protection mode updated to: **{mode.name}**.",
        ephemeral=True,
    )


@bot.tree.command(name="set-vouch-channel", description="[Owner] Set the dedicated channel where all vouches are posted.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(channel="Select #vouches-and-proofs (leave empty to allow vouches in any channel)")
async def set_vouch_channel_cmd(
    interaction: discord.Interaction,
    channel: discord.TextChannel | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_vouch_channel(interaction.guild.id, channel.id if channel else None)
    if channel:
        await interaction.response.send_message(
            f"✅ All verified vouches will now be posted to {channel.mention}.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "✅ Vouch channel restriction cleared — vouches will post wherever the command is run.",
            ephemeral=True,
        )


@bot.tree.command(name="set-deal-log-channel", description="[Owner] Set #deal-logs to automatically log completed ticket vouches.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(channel="Select #deal-logs (leave empty to disable deal audit logging)")
async def set_deal_log_channel_cmd(
    interaction: discord.Interaction,
    channel: discord.TextChannel | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_deal_log_channel(interaction.guild.id, channel.id if channel else None)
    if channel:
        await interaction.response.send_message(
            f"✅ Completed trade vouches will now be logged to {channel.mention}.",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "✅ Deal audit logging disabled.",
            ephemeral=True,
        )


@bot.tree.command(name="set-min-account-age", description="[Owner] Minimum Discord account age (days) required to vouch.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(days="Number of days (0 disables the check; recommended: 7)")
async def set_min_age_cmd(
    interaction: discord.Interaction,
    days: app_commands.Range[int, 0, 365],
) -> None:
    if not await require_owner(interaction):
        return
    db.set_min_account_age(interaction.guild.id, days)
    await interaction.response.send_message(
        f"✅ Minimum account age to submit a vouch is now set to **{days} day(s)**.",
        ephemeral=True,
    )


@bot.tree.command(name="set-commands-channel", description="[Owner] Restrict public bot commands (/profile, /leaderboard, /verify-mm...) to #bot-commands.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(channel="Select #bot-commands (leave empty to allow public commands everywhere)")
async def set_commands_channel_cmd(
    interaction: discord.Interaction,
    channel: discord.TextChannel | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_commands_channel(interaction.guild.id, channel.id if channel else None)
    if channel:
        await interaction.response.send_message(
            f"✅ Public bot commands (`/profile`, `/leaderboard`, `/verify-mm`, `/check-user`, `/fee-calc`) are now restricted to {channel.mention} (plus tickets for trade checks).",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "✅ `#bot-commands` restriction cleared — public commands work in any channel.",
            ephemeral=True,
        )


@bot.tree.command(name="set-trader-roles", description="[Owner] Set roles automatically awarded after 1 and 10 verified trades.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    verified_role="Role awarded after 1+ verified trade (default: auto-matches 'Verified Trader')",
    vip_role="Role awarded after 10+ verified trades (default: auto-matches 'VIP Trader')",
)
async def set_trader_roles_cmd(
    interaction: discord.Interaction,
    verified_role: discord.Role | None = None,
    vip_role: discord.Role | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_trader_roles(
        interaction.guild.id,
        verified_role.id if verified_role else None,
        vip_role.id if vip_role else None,
    )
    v_label = verified_role.mention if verified_role else "auto-match `Verified Trader`"
    vip_label = vip_role.mention if vip_role else "auto-match `VIP Trader`"
    await interaction.response.send_message(
        f"✅ Auto-roles configured: **1+ trade** → {v_label}, **10+ trades** → {vip_label}.\n"
        "⚠️ Make sure the bot's role sits **above** both roles in Server Settings → Roles.",
        ephemeral=True,
    )


@bot.tree.command(name="sync-trader-roles", description="[Owner] Retroactively assign Verified/VIP Trader roles to all recorded traders.")
@app_commands.default_permissions(administrator=True)
async def sync_trader_roles_cmd(interaction: discord.Interaction) -> None:
    if not await require_owner(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    trader_ids = db.get_all_trader_ids(interaction.guild.id)
    verified_added = 0
    vip_added = 0
    for uid in trader_ids:
        v_ok, vip_ok = await sync_trader_roles(interaction.guild, uid)
        if v_ok:
            verified_added += 1
        if vip_ok:
            vip_added += 1
    await interaction.followup.send(
        f"✅ Checked **{len(trader_ids)}** trader(s): granted **Verified Trader** to `{verified_added}` and **VIP Trader** to `{vip_added}`.",
        ephemeral=True,
    )


@bot.tree.command(name="set-mm-info", description="[Owner] Set verified collateral & payment info shown in /verify-mm.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    user="Official Middleman member",
    collateral="Verified security deposit (e.g. $2,000 USD Verified)",
    payment_methods="Supported payment methods (e.g. LTC, USDT, SOL, BTC, Revolut)",
    notes="Optional extra notes or timezone",
)
async def set_mm_info_cmd(
    interaction: discord.Interaction,
    user: discord.Member,
    collateral: app_commands.Range[str, 1, 100],
    payment_methods: app_commands.Range[str, 1, 150] = "LTC, USDT, SOL, BTC",
    notes: app_commands.Range[str, 1, 200] | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    db.set_mm_profile(
        interaction.guild.id,
        user.id,
        collateral=collateral.strip(),
        payment_methods=payment_methods.strip(),
        notes=notes.strip() if notes else None,
    )
    await interaction.response.send_message(
        f"✅ Updated `/verify-mm` details for {user.mention} (**{collateral.strip()}** | {payment_methods.strip()}).",
        ephemeral=True,
    )


@bot.tree.command(name="setup-stats-channels", description="[Owner] Create locked server statistics channels at the very top of the server.")
@app_commands.default_permissions(administrator=True)
async def setup_stats_channels_cmd(interaction: discord.Interaction) -> None:
    if not await require_owner(interaction):
        return
    await interaction.response.defer(ephemeral=True)

    guild = interaction.guild
    settings = db.get_settings(guild.id)
    for key in (
        "stats_members_channel_id",
        "stats_vouches_channel_id",
        "stats_volume_channel_id",
        "stats_category_id",
    ):
        old_id = settings.get(key)
        if old_id:
            old_ch = guild.get_channel(old_id)
            if old_ch:
                try:
                    await old_ch.delete(reason="Rebuilding TrustBridge server stats channels")
                except (discord.Forbidden, discord.HTTPException):
                    pass

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, manage_channels=True, connect=True),
    }

    try:
        category = await guild.create_category(
            name="📊 SERVER STATS",
            overwrites=overwrites,
            position=0,
            reason="TrustBridge live server statistics",
        )
        overview = db.get_guild_overview_stats(guild.id)
        member_count = guild.member_count or len(guild.members)

        ch_members = await guild.create_voice_channel(
            name=f"👥 Members: {member_count:,}",
            category=category,
            overwrites=overwrites,
            reason="TrustBridge live member counter",
        )
        ch_vouches = await guild.create_voice_channel(
            name=f"🛡️ Verified Deals: {overview['total_vouches']:,}",
            category=category,
            overwrites=overwrites,
            reason="TrustBridge live verified deal counter",
        )
        ch_volume = await guild.create_voice_channel(
            name=f"💰 Volume: €{overview['total_volume']:,.0f}",
            category=category,
            overwrites=overwrites,
            reason="TrustBridge live volume counter",
        )
    except discord.Forbidden:
        await interaction.followup.send(
            "❌ Missing `Manage Channels` permission to create the stats category and voice channels.",
            ephemeral=True,
        )
        return

    db.set_stats_channels(guild.id, category.id, ch_members.id, ch_vouches.id, ch_volume.id)
    bot.last_stats_sync[guild.id] = time.monotonic()
    await interaction.followup.send(
        "✅ Created **📊 SERVER STATS** at the top of your server! It updates automatically every ~6–10 minutes (respecting Discord's channel rename limits).",
        ephemeral=True,
    )


@bot.tree.command(name="refresh-stats", description="[Owner] Force an immediate refresh of the top server stats channels.")
@app_commands.default_permissions(administrator=True)
async def refresh_stats_cmd(interaction: discord.Interaction) -> None:
    if not await require_owner(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    updated = await update_guild_stats_channels(interaction.guild, force=True)
    if updated:
        await interaction.followup.send("✅ Server stats channels refreshed.", ephemeral=True)
    else:
        await interaction.followup.send(
            "ℹ️ Stats channels are already up to date (or not set up yet — run `/setup-stats-channels`).",
            ephemeral=True,
        )


@bot.tree.command(name="remove-stats-channels", description="[Owner] Delete the top server stats channels and disable auto-updates.")
@app_commands.default_permissions(administrator=True)
async def remove_stats_channels_cmd(interaction: discord.Interaction) -> None:
    if not await require_owner(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    settings = db.get_settings(guild.id)
    removed = 0
    for key in (
        "stats_members_channel_id",
        "stats_vouches_channel_id",
        "stats_volume_channel_id",
        "stats_category_id",
    ):
        ch_id = settings.get(key)
        if ch_id:
            ch = guild.get_channel(ch_id)
            if ch:
                try:
                    await ch.delete(reason="Removed TrustBridge stats channels")
                    removed += 1
                except (discord.Forbidden, discord.HTTPException):
                    pass
    db.set_stats_channels(guild.id, None, None, None, None)
    await interaction.followup.send(f"🗑️ Removed **{removed}** stats channel(s)/category.", ephemeral=True)


@bot.tree.command(name="set-bump-reminder", description="[Owner] Configure the Disboard 2h bump reminder and ping roles.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    enabled="Enable or disable automatic 2h Disboard bump reminders (default: True)",
    roles="Optional: paste @Role mentions or IDs, or type 'auto' for @Owner @Executive @Senior Moderator @Moderator",
)
async def set_bump_reminder_cmd(
    interaction: discord.Interaction,
    enabled: bool = True,
    roles: str | None = None,
) -> None:
    if not await require_owner(interaction):
        return
    guild = interaction.guild
    parsed_role_ids: list[int] | None = None
    clear_roles = False

    if roles is not None:
        raw_roles = roles.strip()
        if raw_roles.lower() in {"auto", "default", "reset"}:
            clear_roles = True
        else:
            found_ids: list[int] = []
            for m in ROLE_MENTION_OR_ID_RE.finditer(raw_roles):
                rid = int(m.group(1))
                role_obj = guild.get_role(rid)
                if role_obj and rid not in found_ids and not role_obj.is_default():
                    found_ids.append(rid)
            if not found_ids:
                await interaction.response.send_message(
                    "❌ No valid roles found in `roles`. Paste `@Role` mentions or type `auto`.",
                    ephemeral=True,
                )
                return
            parsed_role_ids = found_ids

    cfg = db.configure_bump_reminder(
        guild.id,
        enabled=enabled,
        channel_id=BUMP_NOTIFICATION_CHANNEL_ID,
        role_ids=parsed_role_ids,
        clear_roles=clear_roles,
    )
    resolved_roles = resolve_bump_ping_roles(guild, cfg)
    roles_display = ", ".join(r.mention for r in resolved_roles) if resolved_roles else "None matched (`@Owner`, `@Executive`, `@Senior Moderator`, `@Moderator`)"
    state_label = "ENABLED" if cfg.get("enabled", 1) else "DISABLED"

    await interaction.response.send_message(
        f"✅ **Disboard Bump Reminder `{state_label}`**\n"
        f"• **Channel:** <#{BUMP_NOTIFICATION_CHANNEL_ID}>\n"
        f"• **Ping Roles:** {roles_display}",
        ephemeral=True,
    )


@bot.tree.command(name="bump-status", description="Check the Disboard 2h bump cooldown and reminder configuration.")
async def bump_status_cmd(interaction: discord.Interaction) -> None:
    guild = interaction.guild
    if not guild:
        return
    cfg = db.get_bump_reminder(guild.id)
    now_ts = int(time.time())
    resolved_roles = resolve_bump_ping_roles(guild, cfg)
    roles_display = ", ".join(r.mention for r in resolved_roles) if resolved_roles else "No matching staff roles found"

    if not cfg or not cfg.get("next_bump_at"):
        desc = (
            "No `/bump` recorded yet since reminder tracking was enabled.\n"
            "Run Disboard's **`/bump`** once in your bot commands channel and the 2-hour timer will start automatically."
        )
    else:
        next_ts = cfg["next_bump_at"]
        if next_ts <= now_ts:
            countdown = "**Ready now!** Run `/bump`!"
        else:
            countdown = f"<t:{next_ts}:R> (at <t:{next_ts}:t>)"
        desc = (
            f"**Status:** {'Enabled' if cfg.get('enabled', 1) else 'Disabled'}\n"
            f"**Next Bump:** {countdown}\n"
            f"**Reminder Channel:** <#{BUMP_NOTIFICATION_CHANNEL_ID}>\n"
            f"**Roles Pinged:** {roles_display}"
        )

    embed = make_embed(
        title="⏱️ Disboard Bump Tracker",
        description=desc,
        color=COLOR_EMERALD,
        guild=guild,
        footer_text="TrustBridge Auto Bump Reminder",
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="telegram-test", description="[Owner] Send a test alert and inspect Telegram Monitor status.")
@app_commands.default_permissions(administrator=True)
async def telegram_test_cmd(interaction: discord.Interaction) -> None:
    if not await require_owner(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    mon = bot.telegram_monitor
    if not mon:
        await interaction.followup.send(
            "⚠️ **Telegram Monitor is inactive.**\n"
            "Set `TELEGRAM_BOT_TOKEN` (and optional `TELEGRAM_CHAT_ID`) in Railway Variables / `.env` and restart the bot.",
            ephemeral=True,
        )
        return
    try:
        await mon.send_direct(
            f"<b>✅ TrustBridge Test Alert</b>\n"
            f"Triggered by @{interaction.user.name} from <b>{interaction.guild.name}</b>."
        )
        await interaction.followup.send(
            f"✅ Test alert sent to Telegram chat `{mon.config.telegram_chat_id}`!\n"
            f"• Monitored categories: `{len(mon.config.category_ids)}` | roles: `{len(mon.config.role_ids)}`",
            ephemeral=True,
        )
    except Exception as exc:
        await interaction.followup.send(f"❌ Telegram send failed: `{exc}`", ephemeral=True)


@bot.tree.command(name="delete-vouch", description="[Owner] Remove a fraudulent or mistaken vouch by its ID.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    vouch_id="The numeric Vouch ID (e.g. 12)",
    delete_message="Also delete the bot's posted embed message in Discord (default: True)",
)
async def delete_vouch_cmd(
    interaction: discord.Interaction,
    vouch_id: int,
    delete_message: bool = True,
) -> None:
    if not await require_owner(interaction):
        return
    existing = db.get_vouch_by_id(interaction.guild.id, vouch_id)
    if not existing:
        await interaction.response.send_message(f"❌ Vouch `#{vouch_id}` was not found.", ephemeral=True)
        return

    db.delete_vouch(interaction.guild.id, vouch_id)
    schedule_stats_refresh(interaction.guild)
    msg_removed = 0
    if delete_message:
        msg_removed = await cleanup_deleted_messages(interaction.guild, [existing])
    extra = " and its Discord embed message was removed" if msg_removed else ""
    await interaction.response.send_message(f"🗑️ Vouch `#{vouch_id}` has been deleted{extra}.", ephemeral=True)


@bot.tree.command(
    name="reset-user-vouches",
    description="[Owner] Wipe all vouches for a specific user from DB, profile, and leaderboard.",
)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    user="Server member whose vouches should be wiped",
    custom_name="Or exact custom Middleman name (if not a server member)",
    delete_messages="Also delete the bot's old vouch embed messages from Discord (default: True)",
)
async def reset_user_vouches_cmd(
    interaction: discord.Interaction,
    user: discord.Member | None = None,
    custom_name: str | None = None,
    delete_messages: bool = True,
) -> None:
    if not await require_owner(interaction):
        return
    if not user and not custom_name:
        await interaction.response.send_message(
            "❌ Provide either `user` or `custom_name` to reset.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    deleted_rows = db.delete_user_vouches(
        interaction.guild.id,
        target_id=user.id if user else None,
        target_name=custom_name.strip() if custom_name else None,
    )
    schedule_stats_refresh(interaction.guild)
    msg_removed = 0
    if delete_messages and deleted_rows:
        msg_removed = await cleanup_deleted_messages(interaction.guild, deleted_rows)

    label = user.mention if user else f"**{custom_name.strip()}**"
    await interaction.followup.send(
        f"🧹 Wiped **{len(deleted_rows)}** vouch(es) for {label} "
        f"(deleted **{msg_removed}** Discord message(s)). They are now removed from `/profile` and `/leaderboard`.",
        ephemeral=True,
    )


@bot.tree.command(
    name="reset-all-vouches",
    description="[Owner] Wipe ALL vouches on this server (resets leaderboard, profiles, and #ID).",
)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    confirm="Type RESET in all caps to confirm wiping every vouch",
    delete_messages="Also delete the bot's old vouch embed messages from Discord (default: True)",
)
async def reset_all_vouches_cmd(
    interaction: discord.Interaction,
    confirm: str,
    delete_messages: bool = True,
) -> None:
    if not await require_owner(interaction):
        return
    if confirm.strip() != "RESET":
        await interaction.response.send_message(
            "❌ Safety check failed: type `RESET` in `confirm` to wipe all vouches.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    deleted_rows = db.reset_all_vouches(interaction.guild.id)
    schedule_stats_refresh(interaction.guild)
    msg_removed = 0
    if delete_messages and deleted_rows:
        msg_removed = await cleanup_deleted_messages(interaction.guild, deleted_rows)

    await interaction.followup.send(
        f"🧹 **All vouches reset!** Removed **{len(deleted_rows)}** record(s) from the database "
        f"(deleted **{msg_removed}** Discord embed message(s)). Leaderboard and profiles are now completely empty.",
        ephemeral=True,
    )


@bot.command(name="sync")
async def sync_prefix_cmd(ctx: commands.Context) -> None:
    """Emergency Owner-only command to instantly sync slash commands to this server."""
    if not ctx.guild or not isinstance(ctx.author, discord.Member):
        return
    if not is_owner(ctx.guild, ctx.author):
        return
    bot.tree.copy_global_to(guild=ctx.guild)
    synced = await bot.tree.sync(guild=ctx.guild)
    await ctx.reply(f"✅ Synced {len(synced)} slash commands instantly to **{ctx.guild.name}**.", delete_after=10)


def main() -> None:
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == "SEM_VLOZ_SVOJ_DISCORD_BOT_TOKEN":
        raise RuntimeError(
            "Missing DISCORD_TOKEN in .env file! Open .env and paste your Discord Bot Token."
        )
    try:
        bot.run(token)
    except discord.PrivilegedIntentsRequired:
        if os.getenv("TB_NO_MEMBERS_INTENT", "") != "1":
            print(
                "⚠️ Server Members Intent is disabled in Discord Developer Portal! "
                "Restarting without members intent (enable it for join/leave alerts)."
            )
            os.environ["TB_NO_MEMBERS_INTENT"] = "1"
            os.execv(sys.executable, [sys.executable, *sys.argv])
        elif os.getenv("TB_NO_MSG_INTENT", "") != "1":
            print(
                "⚠️ Message Content Intent is disabled in Discord Developer Portal! "
                "Restarting with default intents only (enable it for !sync, Disboard text & Telegram keywords)."
            )
            os.environ["TB_NO_MSG_INTENT"] = "1"
            os.execv(sys.executable, [sys.executable, *sys.argv])
        raise


if __name__ == "__main__":
    main()
