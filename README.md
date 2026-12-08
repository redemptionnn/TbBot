# TrustBridge Official Discord Bot (`TbBot`)

Official reputation, escrow utility, verification, and administration Discord bot for **[Trust Bridge](https://trstbrdg.live)** — built with `discord.py` (`>=2.7.0`) and backed by SQLite (`db.py`).

---

## Features

- **Verified Escrow Vouch System (`/vouch`, `/unlock-vouch`)**
  - Ticket-gated vouching (`strict`, `ticket_only`, or `anywhere` modes) with account-age checks, anti-self-vouching, and one-vouch-per-ticket protection.
  - Posts branded verification embeds to your designated vouch channel and optional audit entries to `#deal-logs`.
- **Reputation & Anti-Scam Tools (`/profile`, `/leaderboard`, `/verify-mm`, `/check-user`, `/fee-calc`)**
  - Automatic rank badge detection from server roles (`Founder`, `Head Middleman`, `Senior Middleman`, `Official Middleman`, `VIP Trader`, `Verified Trader`).
  - Automatic `Verified Trader` (1+ verified deal) and `VIP Trader` (10+ verified deals) role assignment.
  - Official Middleman verifier (`/verify-mm`) showing verified collateral & accepted payment methods.
  - Built-in escrow fee calculator (`/fee-calc`) matching `trstbrdg.live`.
- **Disboard 2h Bump Reminder (`/set-bump-reminder`, `/bump-status`)**
  - Automatically detects successful Disboard `/bump` responses, tracks the 2-hour cooldown persistently in SQLite (survives Railway restarts), and sends confirmations and reminders to the fixed staff channel `1579968686671007799`.
- **Official Discord → Telegram Monitor (`/telegram-test` + Telegram bot commands)**
  - Legally replaces single-account monitoring directly through official Discord Bot API events: alerts Telegram on role pings, direct mentions, keywords (`scam`, `refund`, `urgent`, `ban`), self-promo/invite links, new ticket channels (`ticket-`/`ticket_`), and member joins/leaves, plus a `23:59` daily summary and bidirectional Telegram commands (`/status`, `/available`, `/off`, `/oncall`, `/pause`, `/resume`, `/quiet`, `/roles`, `/summary`, `/test`).
- **Owner / Admin Controls & Console**
  - Secret admin panel (`/vouch-console`) with persistent modal workflows and `/custom-vouch`.
  - Branded messaging (`/say`, `/embed`) and live locked server stats voice channels (`/setup-stats-channels`, `/refresh-stats`, `/remove-stats-channels`).

---

## Repository Structure

```text
.
├── bot.py                # Main Discord bot entrypoint & slash commands
├── db.py                 # SQLite persistence layer (respects DB_PATH env var)
├── telegram_monitor.py   # Discord -> Telegram alerts, commands & daily summary module
├── monitor_config.json   # Guild, category, role, keyword & self-promo monitor settings
├── requirements.txt      # Python dependencies (discord.py, python-dotenv)
├── Procfile              # Worker process definition for PaaS deployments
├── railway.toml          # Railway Railpack build & worker start config
├── .env.example          # Environment variable template (safe to commit)
├── .gitignore            # Excludes .env, .venv, __pycache__, and local *.db files
└── README.md             # Documentation & Railway deployment guide
```

---

## Commands Reference

### Public & Client Commands
| Command | Description |
| :--- | :--- |
| `/vouch` | Leave a verified vouch (amount, currency, 1–5★ rating, comment, optional proof). |
| `/profile [user]` | View reputation stats, deal volume breakdown, and recent reviews. |
| `/leaderboard` | Display the top Middlemen and Traders by verified vouches and volume. |
| `/verify-mm <user_or_id>` | Verify if a user or Discord ID is an Official TrustBridge Middleman. |
| `/check-user [user]` | Inspect a member's Discord account age, server tenure, and trade history. |
| `/fee-calc <amount>` | Calculate the official TrustBridge escrow fee for a given EUR amount. |
| `/bump-status` | Check the remaining Disboard 2h bump cooldown and reminder roles. |

### Middleman Commands
| Command | Description |
| :--- | :--- |
| `/unlock-vouch [middleman]` | Unlock an active trade ticket and attach a **Leave Verified Vouch** button. |

### Owner / Admin Configuration Commands
| Command | Description |
| :--- | :--- |
| `/say` | Send a plain text message as the bot into a selected channel. |
| `/embed` | Open a rich embed builder modal and post as the bot. |
| `/vouch-console [channel]` | Post the persistent Owner vouch console panel in a private channel. |
| `/custom-vouch` | Dispatch a custom formatted vouch embed directly. |
| `/set-owner-role <role>` | Set the exclusive Owner role required for admin bot commands. |
| `/set-middleman-role <role>` | Set the Middleman role allowed to run `/unlock-vouch`. |
| `/set-ticket-category <category>` | Set the category where active escrow tickets are created. |
| `/set-vouch-mode <mode>` | Switch between `strict`, `ticket_only`, and `anywhere`. |
| `/set-vouch-channel [channel]` | Set `#vouches-and-proofs` as the vouch output channel. |
| `/set-deal-log-channel [channel]` | Set `#deal-logs` for automated ticket audit logs. |
| `/set-commands-channel [channel]` | Restrict public commands (`/profile`, `/leaderboard`, etc.) to `#bot-commands`. |
| `/set-min-account-age <days>` | Minimum Discord account age required to vouch (default: `7` days). |
| `/set-trader-roles` | Configure `Verified Trader` and `VIP Trader` roles. |
| `/sync-trader-roles` | Retroactively sync trader milestone roles across recorded deals. |
| `/set-mm-info` | Configure verified collateral & payment methods shown in `/verify-mm`. |
| `/setup-stats-channels` | Create top locked server stats channels. |
| `/refresh-stats` | Force an immediate refresh of the server stats channels. |
| `/remove-stats-channels` | Remove server stats channels and disable auto-updates. |
| `/set-bump-reminder` | Enable or disable the Disboard 2h reminder and configure ping roles. Notifications go to staff channel `1579968686671007799`. |
| `/telegram-test` | Send a test Telegram alert and verify Telegram Monitor status. |
| `/delete-vouch <vouch_id>` | Remove a specific vouch from SQLite and Discord. |
| `/reset-user-vouches` | Clear all vouches for a user from DB, stats, and Discord messages. |
| `/reset-all-vouches <confirm>` | Reset all server vouches (`confirm: RESET`). |
| `!sync` | Owner fallback text command to force-sync guild slash commands. |

---

## Deploying to Railway (24/7 Cloud Hosting)

Because Railway containers use ephemeral filesystems by default, attach a **Volume** so your `vouches.db` SQLite database persists across restarts and redeploys.

1. **Create Project on Railway:**
   - Go to [Railway](https://railway.app) → **New Project** → **Deploy from GitHub repo** → select **`TbBot`**.
2. **Add Persistent Storage (Important!):**
   - Open your service → **Right-click / Add Volume** → set **Mount Path** to:
     ```text
     /data
     ```
3. **Configure Environment Variables (`Variables` tab):**
   Add the following variables:
   - `DISCORD_TOKEN` = `<your Discord bot token>`
   - `DB_PATH` = `/data/vouches.db`
   - `TELEGRAM_BOT_TOKEN` = `<your @BotFather token>` *(optional — enables Telegram Monitor)*
   - `TELEGRAM_CHAT_ID` = `8955258127` *(optional override for `monitor_config.json`)*
4. **Verify Worker Config:**
   - Both `Procfile` (`worker: python bot.py`) and `railway.toml` (`startCommand = "python bot.py"`) are already configured.
   - Ensure **Public Networking** is disabled (Discord bots use WebSocket Gateway and do not expose an HTTP port).
5. **Turn Off Any Local PC Instance:**
   - Stop `start_bot.bat` on your computer before running on Railway so two instances do not compete for the same token.

---

## Local Development

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Edit .env and insert your DISCORD_TOKEN

python bot.py
```

---

## Discord Server First-Time Setup Checklist

After inviting the bot (`bot` + `applications.commands` scopes, `Administrator` permission), enabling both **Message Content Intent** and **Server Members Intent** under **Bot → Privileged Gateway Intents** in Discord Developer Portal (used by `!sync`, Disboard bump detection, and the Telegram monitor), and placing its role high in **Server Settings → Roles**:

1. `/set-owner-role` & `/set-middleman-role`
2. `/set-vouch-channel #vouches-and-proofs`
3. `/set-deal-log-channel #deal-logs`
4. `/set-ticket-category <Tickets Category>` & `/set-vouch-mode strict`
5. `/set-mm-info` for each official middleman (`@phidelio`, `@.whiteshift.`, `@xchiarr`, `@egoxstaa`, `@verdantinho`)
6. `/vouch-console` inside your private staff/owner channel
