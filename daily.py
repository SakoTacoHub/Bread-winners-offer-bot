"""Post one daily 'Today's Top Offers' message to #hot-offers (HOOK_HOT).

Uses posted-messages.json written by bot.py. Records made before payout/url were saved are filled in by
re-fetching the offer lists. Posts nothing when HOOK_HOT is not set.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import requests

import bot
from fetch_offers import fetch_site

GUILD_ID = "1587628679905804483"
POSTED_FILE = bot.POSTED_FILE
PUBLIC_HOOKS = {"HOOK_US", "HOOK_GLOBAL", "HOOK_GAMES", "HOOK_CASINO", "HOOK_SUBSCRIPTION", "HOOK_FINANCIAL"}
TOP_N = 10


def parse_time(value):
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def pt_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Los_Angeles"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=-8)))


def recent_public(posted, now):
    cutoff = now - timedelta(hours=24)
    out = []
    for rec in posted:
        if rec.get("hook") not in PUBLIC_HOOKS or rec.get("unverified"):
            continue
        if not rec.get("message_id") or not rec.get("channel_id"):
            continue
        t = parse_time(rec.get("posted_at"))
        if t and t >= cutoff:
            out.append(rec)
    return out


def fill_missing(records):
    """Old records have no payout/url: look the offer up again by site + offer id."""
    need = {r.get("site") for r in records if r.get("payout_usd") is None or not r.get("url")}
    lookup = {}
    for site in need:
        if site not in bot.SITES:
            continue
        try:
            for o in fetch_site(site, bot.ALL_PAGES):
                lookup[(site, str(o["id"]))] = o
        except Exception as e:
            print(f"{site}: re-fetch failed ({type(e).__name__})")
    for r in records:
        o = lookup.get((r.get("site"), str(r.get("offer_id"))))
        if not o:
            continue
        if r.get("payout_usd") is None:
            r["payout_usd"] = o.get("payout_usd")
        if not r.get("url"):
            r["url"] = o.get("url")
    return records


def build_message(records, now_pt):
    title = f"🔥 Today's Top Offers ({now_pt.strftime('%b')} {now_pt.day})"
    lines = [title]
    if not records:
        lines.append("No offers were posted in the last 24 hours.")
        return "\n".join(lines)
    for i, r in enumerate(records, 1):
        site = r.get("site_name") or bot.SITES.get(r.get("site"), r.get("site") or "")
        payout = r.get("payout_usd")
        money = f"${payout:,.2f}" if isinstance(payout, (int, float)) else "payout: see offer"
        link = f"https://discord.com/channels/{GUILD_ID}/{r['channel_id']}/{r['message_id']}"
        name = str(r.get("name") or "Offer").strip()
        lines.append(f"{i}. {name} — {money} — {site} — [View post]({link})")
    text = "\n".join(lines)
    while len(text) > 2000 and len(lines) > 2:
        lines.pop()
        text = "\n".join(lines)
    return text


def main():
    hook = os.environ.get("HOOK_HOT", "").strip()
    if not hook:
        print("HOOK_HOT is not set; skipping the daily top offers post.")
        return 0
    try:
        with open(POSTED_FILE) as f:
            posted = json.load(f)
    except (FileNotFoundError, ValueError):
        posted = []
    now = datetime.now(timezone.utc)
    records = recent_public(posted, now)
    records = fill_missing(records)
    # one entry per offer (same site + offer id), keep the highest payout
    best = {}
    for r in records:
        key = (r.get("site"), str(r.get("offer_id"))) if r.get("offer_id") else ("msg", r["message_id"])
        if key not in best or (r.get("payout_usd") or 0) > (best[key].get("payout_usd") or 0):
            best[key] = r
    top = sorted(best.values(), key=lambda r: r.get("payout_usd") or 0, reverse=True)[:TOP_N]
    text = build_message(top, pt_now())
    role = bot.load_roles().get("DAILY")
    payload = {"content": text, "allowed_mentions": {"parse": []}}
    if role:
        payload["content"] = (f"<@&{role}>\n" + text)[:2000]
        payload["allowed_mentions"] = {"roles": [role]}
    if os.environ.get("DAILY_DRY_RUN"):
        print(payload["content"])
        return 0
    r = requests.post(hook, params={"wait": "true"}, timeout=30, json=payload)
    r.raise_for_status()
    print(f"Daily top offers posted: {len(top)} offers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
