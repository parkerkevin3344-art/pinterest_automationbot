#!/usr/bin/env python3
"""
Pinterest Analytics Telegram Bot
Commands:
  /start        - Welcome message
  /help         - List commands
  /latest       - Analytics for 2 days ago (most recent available)
  /weekly       - Last 7 days summary in chat + CSV
  /monthly      - Last 30 days summary in chat + CSV
  /2months      - Last 60 days summary in chat + CSV
  /3months      - Last 90 days summary in chat + CSV
  /6months      - Last 180 days summary in chat + CSV
"""

import os
import io
import csv
import logging
import requests
from datetime import timedelta, date
from telegram import Update, InputFile
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)
from dotenv import load_dotenv

load_dotenv()

# ── Configuration ──────────────────────────────────────────────────────────────
TELEGRAM_TOKEN  = os.getenv("TELEGRAM_BOT_TOKEN")
PINTEREST_TOKEN = os.getenv("PINTEREST_ACCESS_TOKEN")
PINTEREST_BASE  = "https://api.pinterest.com/v5"

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger(__name__)

# ── Metrics config ─────────────────────────────────────────────────────────────

METRIC_KEYS = [
    "IMPRESSION",
    "ENGAGEMENT",
    "ENGAGEMENT_RATE",
    "PIN_CLICK",
    "PIN_CLICK_RATE",
    "OUTBOUND_CLICK",
    "OUTBOUND_CLICK_RATE",
    "SAVE",
    "SAVE_RATE",
]

RATE_METRICS = {"ENGAGEMENT_RATE", "PIN_CLICK_RATE", "OUTBOUND_CLICK_RATE", "SAVE_RATE"}

EMOJI = {
    "IMPRESSION":          "👁️",
    "ENGAGEMENT":          "💬",
    "ENGAGEMENT_RATE":     "📈",
    "PIN_CLICK":           "📌",
    "PIN_CLICK_RATE":      "🖱️",
    "OUTBOUND_CLICK":      "🔗",
    "OUTBOUND_CLICK_RATE": "📊",
    "SAVE":                "❤️",
    "SAVE_RATE":           "💾",
}

LABELS = {
    "IMPRESSION":          "Impressions",
    "ENGAGEMENT":          "Engagements",
    "ENGAGEMENT_RATE":     "Engagement Rate",
    "PIN_CLICK":           "Pin Clicks",
    "PIN_CLICK_RATE":      "Pin Click Rate",
    "OUTBOUND_CLICK":      "Outbound Clicks",
    "OUTBOUND_CLICK_RATE": "Outbound Click Rate",
    "SAVE":                "Saves",
    "SAVE_RATE":           "Save Rate",
}

CSV_HEADERS = [
    "Date",
    "Impressions",
    "Engagements",
    "Engagement Rate",
    "Pin Clicks",
    "Pin Click Rate",
    "Outbound Clicks",
    "Outbound Click Rate",
    "Saves",
    "Save Rate",
]

# ── Pinterest API ──────────────────────────────────────────────────────────────

def pinterest_headers() -> dict:
    return {
        "Authorization": f"Bearer {PINTEREST_TOKEN}",
        "Content-Type":  "application/json",
    }


def get_user_analytics(start: date, end: date) -> dict:
    params = {
        "start_date":   start.strftime("%Y-%m-%d"),
        "end_date":     end.strftime("%Y-%m-%d"),
        "metric_types": ",".join(METRIC_KEYS),
        "split_field":  "NO_SPLIT",
    }
    r = requests.get(
        f"{PINTEREST_BASE}/user_account/analytics",
        headers=pinterest_headers(),
        params=params,
        timeout=15,
    )
    r.raise_for_status()
    return r.json()


def flatten_analytics(raw: dict) -> dict[str, dict]:
    result = {}
    daily = raw.get("all", {}).get("daily_metrics", [])
    for entry in daily:
        d = entry.get("date", "")
        result[d] = entry.get("metrics", {})
    return result


# ── Formatting helpers ─────────────────────────────────────────────────────────

def fmt_number(n) -> str:
    try:
        n = float(n)
        if n >= 1_000_000:
            return f"{n/1_000_000:.2f}M"
        if n >= 1_000:
            return f"{n/1_000:.1f}K"
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return str(n)


def fmt_metric(key: str, val) -> str:
    try:
        v = float(val or 0)
        if key in RATE_METRICS:
            return f"{v * 100:.2f}%"
        return fmt_number(v)
    except (TypeError, ValueError):
        return str(val)


def fmt_date_csv(date_str: str) -> str:
    """Convert YYYY-MM-DD to DD-MMM-YYYY so Excel never shows ###."""
    try:
        d = date.fromisoformat(date_str)
        return d.strftime("%d-%b-%Y")
    except ValueError:
        return date_str


def compute_totals_and_averages(daily: dict) -> tuple[dict, dict]:
    totals = {k: 0.0 for k in METRIC_KEYS}
    days   = len(daily)
    for metrics in daily.values():
        for k in METRIC_KEYS:
            totals[k] += float(metrics.get(k, 0) or 0)
    averages = {k: (totals[k] / days if days else 0) for k in METRIC_KEYS}
    return totals, averages


def build_single_day_message(target_date: date, metrics: dict) -> str:
    date_str = target_date.strftime("%d %B %Y")
    lines = [
        "📊 *Pinterest Analytics*",
        f"📅 *{date_str}*",
        "─────────────────────",
    ]
    for key in METRIC_KEYS:
        val = metrics.get(key, 0)
        lines.append(f"{EMOJI[key]} *{LABELS[key]}:* {fmt_metric(key, val)}")
    lines.append("─────────────────────")
    lines.append("_Powered by Pinterest API_ 🔴")
    return "\n".join(lines)


def build_summary_message(title: str, start: date, end: date, daily: dict) -> str:
    totals, averages = compute_totals_and_averages(daily)
    days = len(daily)
    lines = [
        f"📊 *{title}*",
        f"📅 *{start.strftime('%d %b %Y')} → {end.strftime('%d %b %Y')}* ({days} days)",
        "─────────────────────",
        "*📦 Totals*",
    ]
    for key in METRIC_KEYS:
        if key not in RATE_METRICS:
            lines.append(f"{EMOJI[key]} *{LABELS[key]}:* {fmt_metric(key, totals[key])}")
    lines.append("")
    lines.append("*📐 Daily Averages*")
    for key in METRIC_KEYS:
        lines.append(f"{EMOJI[key]} *{LABELS[key]}:* {fmt_metric(key, averages[key])}")
    lines.append("─────────────────────")
    lines.append("_Full day-by-day breakdown in the CSV_ 🔴")
    return "\n".join(lines)


def build_csv(daily: dict) -> io.BytesIO:
    buf    = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_HEADERS)
    writer.writeheader()

    totals = {k: 0.0 for k in METRIC_KEYS}
    days   = len(daily)

    for day_str in sorted(daily.keys()):
        m   = daily[day_str]
        row = {"Date": fmt_date_csv(day_str)}
        for key, label in zip(METRIC_KEYS, CSV_HEADERS[1:]):
            val = float(m.get(key, 0) or 0)
            if key in RATE_METRICS:
                row[label] = f"{val * 100:.2f}%"
            else:
                row[label] = int(val)
            totals[key] += val
        writer.writerow(row)

    # Summary row at bottom
    summary_row = {"Date": "TOTAL / AVG"}
    for key, label in zip(METRIC_KEYS, CSV_HEADERS[1:]):
        if key in RATE_METRICS:
            avg = totals[key] / days if days else 0
            summary_row[label] = f"{avg * 100:.2f}%"
        else:
            summary_row[label] = int(totals[key])
    writer.writerow(summary_row)

    return io.BytesIO(buf.getvalue().encode("utf-8"))


# ── Core fetch helpers ─────────────────────────────────────────────────────────

async def send_single_day(update: Update, target_date: date):
    msg = await update.message.reply_text("⏳ Fetching analytics…")
    try:
        raw      = get_user_analytics(target_date, target_date)
        daily    = flatten_analytics(raw)
        date_key = target_date.strftime("%Y-%m-%d")
        metrics  = daily.get(date_key, {})

        if not metrics:
            await msg.edit_text(
                f"⚠️ No data found for *{target_date.strftime('%d %B %Y')}*.\n"
                "Pinterest data may not be available yet.",
                parse_mode="Markdown",
            )
            return

        await msg.edit_text(build_single_day_message(target_date, metrics), parse_mode="Markdown")

    except requests.HTTPError as e:
        await msg.edit_text(
            f"❌ Pinterest API error: `{e.response.status_code}`\n{e.response.text[:300]}",
            parse_mode="Markdown",
        )
    except Exception as e:
        log.exception("Unexpected error")
        await msg.edit_text(f"❌ Error: {e}")


async def send_range_report(update: Update, title: str, start: date, end: date, filename: str):
    msg = await update.message.reply_text(f"⏳ Fetching *{title}*…", parse_mode="Markdown")
    try:
        today = date.today()
        if end > today:
            end = today

        raw   = get_user_analytics(start, end)
        daily = flatten_analytics(raw)

        # Remove days with all zeros (no data yet)
        daily = {d: m for d, m in daily.items() if any(float(v or 0) > 0 for v in m.values())}

        if not daily:
            await msg.edit_text("⚠️ No data found for this period.", parse_mode="Markdown")
            return

        csv_buf = build_csv(daily)
        summary = build_summary_message(title, start, end, daily)

        # Send CSV first, then summary
        await update.message.reply_document(
            document=InputFile(csv_buf, filename=filename),
            caption=f"📎 Day-by-day breakdown — {title}",
        )
        await msg.edit_text(summary, parse_mode="Markdown")

    except requests.HTTPError as e:
        await msg.edit_text(
            f"❌ Pinterest API error: `{e.response.status_code}`\n{e.response.text[:300]}",
            parse_mode="Markdown",
        )
    except Exception as e:
        log.exception("Unexpected error")
        await msg.edit_text(f"❌ Error: {e}")


# ── Command handlers ───────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (
        "👋 *Welcome to Pinterest Analytics Bot!*\n\n"
        "I fetch your organic Pinterest stats on demand.\n\n"
        "*Commands:*\n"
        "• `/latest` — Most recent day's full analytics\n"
        "• `/weekly` — Last 7 days summary + CSV\n"
        "• `/monthly` — Last 30 days summary + CSV\n"
        "• `/2months` — Last 60 days summary + CSV\n"
        "• `/3months` — Last 90 days summary + CSV\n"
        "• `/6months` — Last 180 days summary + CSV\n"
        "• `/help` — Show this message\n\n"
        "💡 _Pinterest data is available with a ~2 day delay_"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await cmd_start(update, ctx)


async def cmd_latest(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    target = date.today() - timedelta(days=3)
    await send_single_day(update, target)


async def cmd_weekly(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    end   = date.today() - timedelta(days=2)
    start = end - timedelta(days=6)
    await send_range_report(update, "Weekly Report (Last 7 Days)", start, end,
                            f"pinterest_weekly_{end.strftime('%Y%m%d')}.csv")


async def cmd_monthly(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    end   = date.today() - timedelta(days=2)
    start = end - timedelta(days=29)
    await send_range_report(update, "Monthly Report (Last 30 Days)", start, end,
                            f"pinterest_monthly_{end.strftime('%Y%m%d')}.csv")


async def cmd_2months(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    end   = date.today() - timedelta(days=2)
    start = end - timedelta(days=59)
    await send_range_report(update, "2 Month Report (Last 60 Days)", start, end,
                            f"pinterest_2months_{end.strftime('%Y%m%d')}.csv")


async def cmd_3months(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    end   = date.today() - timedelta(days=2)
    start = end - timedelta(days=89)
    await send_range_report(update, "3 Month Report (Last 90 Days)", start, end,
                            f"pinterest_3months_{end.strftime('%Y%m%d')}.csv")


async def cmd_6months(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    end   = date.today() - timedelta(days=2)
    start = end - timedelta(days=179)
    await send_range_report(update, "6 Month Report (Last 180 Days)", start, end,
                            f"pinterest_6months_{end.strftime('%Y%m%d')}.csv")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set in .env")
    if not PINTEREST_TOKEN:
        raise RuntimeError("PINTEREST_ACCESS_TOKEN is not set in .env")

    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start",   cmd_start))
    app.add_handler(CommandHandler("help",    cmd_help))
    app.add_handler(CommandHandler("latest",  cmd_latest))
    app.add_handler(CommandHandler("weekly",  cmd_weekly))
    app.add_handler(CommandHandler("monthly", cmd_monthly))
    app.add_handler(CommandHandler("2months", cmd_2months))
    app.add_handler(CommandHandler("3months", cmd_3months))
    app.add_handler(CommandHandler("6months", cmd_6months))

    log.info("Bot is running…")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
