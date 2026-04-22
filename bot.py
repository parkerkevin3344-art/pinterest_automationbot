#!/usr/bin/env python3
"""
Pinterest Analytics Telegram Bot — Multi Account + Full Analytics
Commands:
  /start        - Welcome message
  /help         - List commands
  /latest       - Most recent day analytics (3 days ago)
  /weekly       - Last 7 days summary + CSV
  /monthly      - Last 30 days summary + CSV
  /2months      - Last 60 days summary + CSV
  /toppins      - Top 10 performing pins (last 30 days)
  /audience     - Audience insights (age, gender, country, device)
  /profile      - Profile overview (followers, views, boards, pins)
  /boards       - Per-board analytics CSV

Accounts loaded from env:
  PINTEREST_ACCOUNT_1_NAME=Browchelyas
  PINTEREST_ACCOUNT_1_TOKEN=pina_xxx
  PINTEREST_ACCOUNT_2_NAME=Brand2
  PINTEREST_ACCOUNT_2_TOKEN=pina_yyy
"""

import os
import io
import csv
import logging
import requests
from datetime import timedelta, date
from telegram import Update, InputFile, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)
from dotenv import load_dotenv

load_dotenv()

# ── Configuration ──────────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
PINTEREST_BASE = "https://api.pinterest.com/v5"

logging.basicConfig(format="%(asctime)s | %(levelname)s | %(message)s", level=logging.INFO)
log = logging.getLogger(__name__)


# ── Load accounts ──────────────────────────────────────────────────────────────
def load_accounts() -> dict[str, str]:
    accounts = {}
    i = 1
    while True:
        name  = os.getenv(f"PINTEREST_ACCOUNT_{i}_NAME")
        token = os.getenv(f"PINTEREST_ACCOUNT_{i}_TOKEN")
        if not name or not token:
            break
        accounts[name] = token
        i += 1
    if not accounts:
        token = os.getenv("PINTEREST_ACCESS_TOKEN")
        name  = os.getenv("PINTEREST_ACCOUNT_NAME", "My Pinterest")
        if token:
            accounts[name] = token
    return accounts


ACCOUNTS = load_accounts()

# ── Metrics config ─────────────────────────────────────────────────────────────

METRIC_KEYS = [
    "IMPRESSION", "ENGAGEMENT", "ENGAGEMENT_RATE",
    "PIN_CLICK", "PIN_CLICK_RATE",
    "OUTBOUND_CLICK", "OUTBOUND_CLICK_RATE",
    "SAVE", "SAVE_RATE",
]
RATE_METRICS = {"ENGAGEMENT_RATE", "PIN_CLICK_RATE", "OUTBOUND_CLICK_RATE", "SAVE_RATE"}

EMOJI = {
    "IMPRESSION": "👁️", "ENGAGEMENT": "💬", "ENGAGEMENT_RATE": "📈",
    "PIN_CLICK": "📌", "PIN_CLICK_RATE": "🖱️",
    "OUTBOUND_CLICK": "🔗", "OUTBOUND_CLICK_RATE": "📊",
    "SAVE": "❤️", "SAVE_RATE": "💾",
}
LABELS = {
    "IMPRESSION": "Impressions", "ENGAGEMENT": "Engagements", "ENGAGEMENT_RATE": "Engagement Rate",
    "PIN_CLICK": "Pin Clicks", "PIN_CLICK_RATE": "Pin Click Rate",
    "OUTBOUND_CLICK": "Outbound Clicks", "OUTBOUND_CLICK_RATE": "Outbound Click Rate",
    "SAVE": "Saves", "SAVE_RATE": "Save Rate",
}
CSV_HEADERS = [
    "Date", "Impressions", "Engagements", "Engagement Rate",
    "Pin Clicks", "Pin Click Rate", "Outbound Clicks", "Outbound Click Rate",
    "Saves", "Save Rate",
]

# ── Pinterest API helpers ──────────────────────────────────────────────────────

def ph(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def get_user_analytics(token: str, start: date, end: date) -> dict:
    params = {
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date":   end.strftime("%Y-%m-%d"),
        "metric_types": ",".join(METRIC_KEYS),
        "split_field": "NO_SPLIT",
    }
    r = requests.get(f"{PINTEREST_BASE}/user_account/analytics", headers=ph(token), params=params, timeout=15)
    r.raise_for_status()
    return r.json()


def get_analytics_chunked(token: str, start: date, end: date) -> dict[str, dict]:
    all_daily = {}
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + timedelta(days=89), end)
        raw = get_user_analytics(token, chunk_start, chunk_end)
        all_daily.update(flatten_analytics(raw))
        chunk_start = chunk_end + timedelta(days=1)
    return all_daily


def flatten_analytics(raw: dict) -> dict[str, dict]:
    result = {}
    for entry in raw.get("all", {}).get("daily_metrics", []):
        result[entry.get("date", "")] = entry.get("metrics", {})
    return result


def get_profile(token: str) -> dict:
    r = requests.get(f"{PINTEREST_BASE}/user_account", headers=ph(token), timeout=15)
    r.raise_for_status()
    return r.json()


def get_top_pins(token: str, start: date, end: date) -> list:
    params = {
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date":   end.strftime("%Y-%m-%d"),
        "metric_types": "IMPRESSION,ENGAGEMENT,PIN_CLICK,OUTBOUND_CLICK,SAVE",
        "sort_by": "IMPRESSION",
        "page_size": 10,
    }
    r = requests.get(f"{PINTEREST_BASE}/user_account/analytics/top_pins", headers=ph(token), params=params, timeout=15)
    r.raise_for_status()
    return r.json().get("items", [])


def get_audience_insights(token: str) -> dict:
    r = requests.get(
        f"{PINTEREST_BASE}/user_account/followers",
        headers=ph(token),
        params={"page_size": 1},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()


def get_boards(token: str) -> list:
    r = requests.get(f"{PINTEREST_BASE}/boards", headers=ph(token), params={"page_size": 100}, timeout=15)
    r.raise_for_status()
    return r.json().get("items", [])


def get_board_pins_count(token: str, board_id: str) -> int:
    try:
        r = requests.get(f"{PINTEREST_BASE}/boards/{board_id}", headers=ph(token), timeout=10)
        r.raise_for_status()
        return r.json().get("pin_count", 0)
    except Exception:
        return 0


# ── Formatting helpers ─────────────────────────────────────────────────────────

def fmt_number(n) -> str:
    try:
        n = float(n)
        if n >= 1_000_000: return f"{n/1_000_000:.2f}M"
        if n >= 1_000: return f"{n/1_000:.1f}K"
        return f"{int(n):,}"
    except: return str(n)


def fmt_metric(key: str, val) -> str:
    try:
        v = float(val or 0)
        return f"{v*100:.2f}%" if key in RATE_METRICS else fmt_number(v)
    except: return str(val)


def fmt_date_csv(date_str: str) -> str:
    try:
        return date.fromisoformat(date_str).strftime("%d-%b-%Y")
    except: return date_str


def compute_totals_and_averages(daily: dict) -> tuple[dict, dict]:
    totals = {k: 0.0 for k in METRIC_KEYS}
    days = len(daily)
    for m in daily.values():
        for k in METRIC_KEYS:
            totals[k] += float(m.get(k, 0) or 0)
    averages = {k: (totals[k] / days if days else 0) for k in METRIC_KEYS}
    return totals, averages


def build_single_day_message(account_name: str, target_date: date, metrics: dict) -> str:
    lines = [
        "📊 *Pinterest Analytics*",
        f"🏷️ *Account: {account_name}*",
        f"📅 *{target_date.strftime('%d %B %Y')}*",
        "─────────────────────",
    ]
    for key in METRIC_KEYS:
        lines.append(f"{EMOJI[key]} *{LABELS[key]}:* {fmt_metric(key, metrics.get(key, 0))}")
    lines.append("─────────────────────")
    lines.append("_Powered by Pinterest API_ 🔴")
    return "\n".join(lines)


def build_summary_message(account_name: str, title: str, start: date, end: date, daily: dict) -> str:
    totals, averages = compute_totals_and_averages(daily)
    days = len(daily)
    lines = [
        f"📊 *{title}*",
        f"🏷️ *Account: {account_name}*",
        f"📅 *{start.strftime('%d %b %Y')} → {end.strftime('%d %b %Y')}* ({days} days)",
        "─────────────────────",
        "*📦 Totals*",
    ]
    for key in METRIC_KEYS:
        if key not in RATE_METRICS:
            lines.append(f"{EMOJI[key]} *{LABELS[key]}:* {fmt_metric(key, totals[key])}")
    lines.append("\n*📐 Daily Averages*")
    for key in METRIC_KEYS:
        lines.append(f"{EMOJI[key]} *{LABELS[key]}:* {fmt_metric(key, averages[key])}")
    lines.append("─────────────────────")
    lines.append("_Full day-by-day breakdown in the CSV_ 🔴")
    return "\n".join(lines)


def build_analytics_csv(daily: dict) -> io.BytesIO:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_HEADERS)
    writer.writeheader()
    totals = {k: 0.0 for k in METRIC_KEYS}
    days = len(daily)
    for day_str in sorted(daily.keys()):
        m = daily[day_str]
        row = {"Date": fmt_date_csv(day_str)}
        for key, label in zip(METRIC_KEYS, CSV_HEADERS[1:]):
            val = float(m.get(key, 0) or 0)
            row[label] = f"{val*100:.2f}%" if key in RATE_METRICS else int(val)
            totals[key] += val
        writer.writerow(row)
    summary_row = {"Date": "TOTAL / AVG"}
    for key, label in zip(METRIC_KEYS, CSV_HEADERS[1:]):
        if key in RATE_METRICS:
            summary_row[label] = f"{(totals[key]/days if days else 0)*100:.2f}%"
        else:
            summary_row[label] = int(totals[key])
    writer.writerow(summary_row)
    return io.BytesIO(buf.getvalue().encode("utf-8"))


def build_top_pins_message(account_name: str, pins: list, start: date, end: date) -> str:
    lines = [
        "📌 *Recent Pins*",
        f"🏷️ *Account: {account_name}*",
        "─────────────────────",
    ]
    for i, pin in enumerate(pins[:10], 1):
        pin_id = pin.get("id", "N/A")
        title  = (pin.get("title") or "No title").replace("*","").replace("_","").replace("`","").replace("[","")
        desc   = (pin.get("description") or "")[:60].replace("*","").replace("_","").replace("`","").replace("[","")
        board  = pin.get("board_id", "N/A")
        link   = pin.get("link") or "No link"
        lines.append(
            f"\n*#{i}* {title}\n"
            f"  ID: {pin_id}\n"
            f"  Board: {board}\n"
            f"  {desc}\n"
            f"  {link}"
        )
    lines.append("\n─────────────────────")
    lines.append("_Your 10 most recent pins_ 🔴")
    return "\n".join(lines)


def build_audience_message(account_name: str, data: dict) -> str:
    profile = get_profile(list(ACCOUNTS.values())[0])
    lines = [
        "👥 *Audience Overview*",
        f"🏷️ *Account: {account_name}*",
        "─────────────────────",
        f"👥 *Total Followers:* {fmt_number(profile.get('follower_count', 0))}",
        f"📅 *Monthly Views:* {fmt_number(profile.get('monthly_views', 0))}",
        f"👣 *Following:* {fmt_number(profile.get('following_count', 0))}",
        "─────────────────────",
        "⚠️ _Detailed audience insights (age, gender, country) require Pinterest API partner approval._",
        "_Use /profile for full account stats_ 🔴",
    ]
    return "\n".join(lines)


def build_boards_csv(account_name: str, boards: list) -> io.BytesIO:
    headers = ["Board Name", "Description", "Pin Count", "Privacy", "Created At", "Board ID"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers)
    writer.writeheader()
    for board in boards:
        writer.writerow({
            "Board Name":  board.get("name", ""),
            "Description": board.get("description", ""),
            "Pin Count":   board.get("pin_count", 0),
            "Privacy":     board.get("privacy", ""),
            "Created At":  board.get("created_at", "")[:10] if board.get("created_at") else "",
            "Board ID":    board.get("id", ""),
        })
    return io.BytesIO(buf.getvalue().encode("utf-8"))


def build_profile_message(account_name: str, profile: dict) -> str:
    lines = [
        "🏠 *Profile Overview*",
        f"🏷️ *Account: {account_name}*",
        "─────────────────────",
        f"👤 *Username:* @{profile.get('username', 'N/A')}",
        f"🏢 *Business Name:* {profile.get('business_name', 'N/A')}",
        f"👥 *Followers:* {fmt_number(profile.get('follower_count', 0))}",
        f"👣 *Following:* {fmt_number(profile.get('following_count', 0))}",
        f"📅 *Monthly Views:* {fmt_number(profile.get('monthly_views', 0))}",
        f"📌 *Total Pins:* {fmt_number(profile.get('pin_count', 0))}",
        f"📋 *Total Boards:* {fmt_number(profile.get('board_count', 0))}",
        f"🔗 *Website:* {profile.get('website_url', 'N/A')}",
        f"📝 *About:* {(profile.get('about') or '')[:100].replace('*','').replace('_','').replace('`','').replace('[','')}",
        "─────────────────────",
        "_Live profile data_ 🔴",
    ]
    return "\n".join(lines)


# ── Account picker ─────────────────────────────────────────────────────────────

def account_keyboard(action: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"📌 {name}", callback_data=f"{action}|{name}")]
        for name in ACCOUNTS.keys()
    ])


def single_account() -> str | None:
    if len(ACCOUNTS) == 1:
        return list(ACCOUNTS.keys())[0]
    return None


# ── Generic command dispatcher ─────────────────────────────────────────────────

async def dispatch(update: Update, action: str, prompt: str):
    name = single_account()
    if name:
        await run_action(update, action, name)
    else:
        await update.message.reply_text(
            f"📌 *{prompt}*\nWhich account?",
            parse_mode="Markdown",
            reply_markup=account_keyboard(action),
        )


# ── Action runner ──────────────────────────────────────────────────────────────

async def run_action(update: Update, action: str, account_name: str):
    token = ACCOUNTS[account_name]
    end   = date.today() - timedelta(days=3)

    if action == "latest":
        await do_single_day(update, account_name, token, end)

    elif action == "weekly":
        await do_range_report(update, account_name, token,
                              "Weekly Report (Last 7 Days)",
                              end - timedelta(days=6), end,
                              f"pinterest_weekly_{account_name}_{end.strftime('%Y%m%d')}.csv")

    elif action == "monthly":
        await do_range_report(update, account_name, token,
                              "Monthly Report (Last 30 Days)",
                              end - timedelta(days=29), end,
                              f"pinterest_monthly_{account_name}_{end.strftime('%Y%m%d')}.csv")

    elif action == "2months":
        await do_range_report(update, account_name, token,
                              "2 Month Report (Last 60 Days)",
                              end - timedelta(days=59), end,
                              f"pinterest_2months_{account_name}_{end.strftime('%Y%m%d')}.csv")

    elif action == "toppins":
        await do_top_pins(update, account_name, token, end, end)

    elif action == "audience":
        await do_audience(update, account_name, token)

    elif action == "profile":
        await do_profile(update, account_name, token)

    elif action == "boards":
        await do_boards(update, account_name, token)


# ── Individual action handlers ─────────────────────────────────────────────────

async def do_single_day(update: Update, account_name: str, token: str, target_date: date):
    msg = await update.message.reply_text("⏳ Fetching analytics…")
    try:
        raw      = get_user_analytics(token, target_date, target_date)
        daily    = flatten_analytics(raw)
        metrics  = daily.get(target_date.strftime("%Y-%m-%d"), {})
        if not metrics:
            await msg.edit_text(
                f"⚠️ No data for *{target_date.strftime('%d %B %Y')}*. Pinterest data may not be ready yet.",
                parse_mode="Markdown")
            return
        await msg.edit_text(build_single_day_message(account_name, target_date, metrics), parse_mode="Markdown")
    except requests.HTTPError as e:
        await msg.edit_text(f"❌ API error: `{e.response.status_code}`\n{e.response.text[:300]}", parse_mode="Markdown")
    except Exception as e:
        log.exception("Error"); await msg.edit_text(f"❌ Error: {e}")


async def do_range_report(update: Update, account_name: str, token: str,
                          title: str, start: date, end: date, filename: str):
    msg = await update.message.reply_text(f"⏳ Fetching *{title}*…", parse_mode="Markdown")
    try:
        daily = get_analytics_chunked(token, start, end)
        daily = {d: m for d, m in daily.items() if any(float(v or 0) > 0 for v in m.values())}
        if not daily:
            await msg.edit_text("⚠️ No data found for this period.", parse_mode="Markdown")
            return
        await update.message.reply_document(
            document=InputFile(build_analytics_csv(daily), filename=filename),
            caption=f"📎 Day-by-day breakdown — {title} — {account_name}",
        )
        await msg.edit_text(build_summary_message(account_name, title, start, end, daily), parse_mode="Markdown")
    except requests.HTTPError as e:
        await msg.edit_text(f"❌ API error: `{e.response.status_code}`\n{e.response.text[:300]}", parse_mode="Markdown")
    except Exception as e:
        log.exception("Error"); await msg.edit_text(f"❌ Error: {e}")


async def do_top_pins(update: Update, account_name: str, token: str, start: date, end: date):
    msg = await update.message.reply_text("⏳ Fetching top pins…")
    try:
        pins = get_top_pins(token, start, end)
        if not pins:
            await msg.edit_text("⚠️ No pin data available for this period.", parse_mode="Markdown")
            return
        await msg.edit_text(build_top_pins_message(account_name, pins, start, end), parse_mode="Markdown")
    except requests.HTTPError as e:
        await msg.edit_text(f"❌ API error: `{e.response.status_code}`\n{e.response.text[:300]}", parse_mode="Markdown")
    except Exception as e:
        log.exception("Error"); await msg.edit_text(f"❌ Error: {e}")


async def do_audience(update: Update, account_name: str, token: str):
    msg = await update.message.reply_text("⏳ Fetching audience insights…")
    try:
        data = get_audience_insights(token)
        await msg.edit_text(build_audience_message(account_name, data), parse_mode="Markdown")
    except requests.HTTPError as e:
        await msg.edit_text(f"❌ API error: `{e.response.status_code}`\n{e.response.text[:300]}", parse_mode="Markdown")
    except Exception as e:
        log.exception("Error"); await msg.edit_text(f"❌ Error: {e}")


async def do_profile(update: Update, account_name: str, token: str):
    msg = await update.message.reply_text("⏳ Fetching profile…")
    try:
        profile = get_profile(token)
        await msg.edit_text(build_profile_message(account_name, profile), parse_mode="Markdown")
    except requests.HTTPError as e:
        await msg.edit_text(f"❌ API error: `{e.response.status_code}`\n{e.response.text[:300]}", parse_mode="Markdown")
    except Exception as e:
        log.exception("Error"); await msg.edit_text(f"❌ Error: {e}")


async def do_boards(update: Update, account_name: str, token: str):
    msg = await update.message.reply_text("⏳ Fetching boards…")
    try:
        boards = get_boards(token)
        if not boards:
            await msg.edit_text("⚠️ No boards found.", parse_mode="Markdown")
            return
        csv_buf  = build_boards_csv(account_name, boards)
        filename = f"pinterest_boards_{account_name}.csv"
        await update.message.reply_document(
            document=InputFile(csv_buf, filename=filename),
            caption=f"📋 *{account_name}* — {len(boards)} boards",
            parse_mode="Markdown",
        )
        await msg.edit_text(
            f"✅ *{account_name}* has *{len(boards)} boards*.\nFull details in the CSV above. 🔴",
            parse_mode="Markdown",
        )
    except requests.HTTPError as e:
        await msg.edit_text(f"❌ API error: `{e.response.status_code}`\n{e.response.text[:300]}", parse_mode="Markdown")
    except Exception as e:
        log.exception("Error"); await msg.edit_text(f"❌ Error: {e}")


# ── Command handlers ───────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 *Welcome to Pinterest Analytics Bot!*\n\n"
        "I fetch your organic Pinterest stats on demand.\n\n"
        "*Analytics Commands:*\n"
        "• `/latest` — Most recent day's full analytics\n"
        "• `/weekly` — Last 7 days summary + CSV\n"
        "• `/monthly` — Last 30 days summary + CSV\n"
        "• `/2months` — Last 60 days summary + CSV\n\n"
        "*Extra Insights:*\n"
        "• `/toppins` — Top 10 performing pins (last 30 days)\n"
        "• `/audience` — Audience insights (age, gender, country, device)\n"
        "• `/profile` — Profile overview (followers, views, pins)\n"
        "• `/boards` — All boards + pin counts as CSV\n\n"
        "• `/help` — Show this message\n\n"
        "💡 _Pinterest analytics have a ~3 day delay_",
        parse_mode="Markdown",
    )

async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await cmd_start(update, ctx)

async def cmd_latest(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "latest", "Latest Analytics")

async def cmd_weekly(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "weekly", "Weekly Report")

async def cmd_monthly(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "monthly", "Monthly Report")

async def cmd_2months(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "2months", "2 Month Report")

async def cmd_toppins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "toppins", "Top Pins")

async def cmd_audience(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "audience", "Audience Insights")

async def cmd_profile(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "profile", "Profile Overview")

async def cmd_boards(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await dispatch(update, "boards", "Boards Report")


# ── Callback handler ───────────────────────────────────────────────────────────

async def handle_account_pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    action, account_name = query.data.split("|", 1)
    if account_name not in ACCOUNTS:
        await query.edit_message_text("❌ Account not found.")
        return
    await query.edit_message_text(
        f"⏳ Fetching *{action}* for *{account_name}*…", parse_mode="Markdown"
    )
    update.message = query.message
    await run_action(update, action, account_name)


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")
    if not ACCOUNTS:
        raise RuntimeError("No Pinterest accounts configured.")

    log.info("Loaded %d account(s): %s", len(ACCOUNTS), ", ".join(ACCOUNTS.keys()))

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start",    cmd_start))
    app.add_handler(CommandHandler("help",     cmd_help))
    app.add_handler(CommandHandler("latest",   cmd_latest))
    app.add_handler(CommandHandler("weekly",   cmd_weekly))
    app.add_handler(CommandHandler("monthly",  cmd_monthly))
    app.add_handler(CommandHandler("2months",  cmd_2months))
    app.add_handler(CommandHandler("toppins",  cmd_toppins))
    app.add_handler(CommandHandler("audience", cmd_audience))
    app.add_handler(CommandHandler("profile",  cmd_profile))
    app.add_handler(CommandHandler("boards",   cmd_boards))
    app.add_handler(CallbackQueryHandler(handle_account_pick))

    log.info("Bot is running…")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
