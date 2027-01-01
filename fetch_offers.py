#!/usr/bin/env python3
"""Read offer lists from supported GPT sites. Requires only: pip install requests.

Most sites expose a public, logged-out list. EarnLynx does not: set EARNLYNX_EMAIL
and EARNLYNX_PASSWORD, or EARNLYNX_SESSION_COOKIE, before fetching that site.
"""
import argparse
import copy
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests

EARNLYNX_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
EARNLYNX_COOKIE_NAMES = (
    "better-auth.session_token",
    "__Secure-better-auth.session_token",
)


def call(method, url, **kwargs):
    r = requests.request(method, url, timeout=90, **kwargs)
    r.raise_for_status()
    return r.json()


def enc(value):
    return quote(str(value), safe="")


def money(value, divisor=1):
    return None if value is None else round(float(value) / divisor, 3)


def paged(fetch, pages):
    """Fetch a bounded number of pages, one second apart."""
    result, seen = [], set()
    first = None
    for page in range(pages):
        if page:
            time.sleep(1)
        data, items, key, more = fetch(page, len(result))
        if first is None:
            first = copy.deepcopy(data)
        new = 0
        for item in items:
            ident = str(item[key])
            if ident not in seen:
                seen.add(ident)
                result.append(item)
                new += 1
        if not more or not new:
            break
    return first, result


def sparkvey(pages):
    def fetch(page, offset):
        d = call("POST", "https://api.sparkvey.com/offers/browse", json={
            "limit": 40, "skip": offset, "sort": "high_to_low_reward",
            "categories": [], "providers": [], "operatingSystems": [],
        })
        if not d.get("success"):
            raise RuntimeError("Sparkvey returned an unsuccessful response")
        return d, d["data"], "offerID", len(d["data"]) == 40 and offset + len(d["data"]) <= 5000
    return paged(fetch, pages)


def rewardflow(pages):
    d = call("POST", "https://jlomcltklwiergleiyxi.supabase.co/functions/v1/get-offers",
             json={"devices": [], "sortBy": "popularity", "limit": 5000})
    return d, d["offers"]


def earnquid(pages):
    d = call("GET", "https://api.earnquid.com/offers/public")
    return d, d


def cashinstyle(pages):
    d = call("GET", "https://cashinstyle.com/walls/panelist_offer_list_ajax.json")
    return d, d["not_started_offers_list"]


def bitrewards(pages):
    def fetch(page, offset):
        body = {"sort": "popularity", "pageSize": 50, "direction": "forward"}
        if page:
            body["cursor"] = page  # zero-based page number, not offset
        d = call("GET", "https://api.bitrewards.gg/trpc/offer.list",
                 params={"input": json.dumps({"json": body}, separators=(",", ":"))})
        result = d["result"]["data"]["json"]
        items = result["offers"]
        return d, items, "id", bool(items) and (page + 1) * 50 < result["count"]
    return paged(fetch, pages)


def _earnlynx_list(data, *keys):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
        nested = data.get("json")
        if nested is not None and nested is not data:
            return _earnlynx_list(nested, *keys)
    raise RuntimeError("EarnLynx returned an unexpected offer list")


def _earnlynx_trpc(session, path):
    """Call a logged-in EarnLynx tRPC query. Auth is checked before input parsing."""
    url = f"https://earnlynx.com/api/trpc/{path}"
    last_error = None
    for params in (None,
                   {"input": json.dumps({"json": None}, separators=(",", ":"))},
                   {"input": json.dumps({"json": {}}, separators=(",", ":"))}):
        r = session.get(url, params=params, timeout=90)
        if r.status_code == 401:
            raise RuntimeError("EarnLynx login expired or was rejected")
        try:
            payload = r.json()
        except ValueError as e:
            last_error = e
            continue
        if isinstance(payload, list):
            payload = payload[0] if payload else {}
        if isinstance(payload, dict) and payload.get("error"):
            err = payload["error"]
            message = ""
            if isinstance(err, dict):
                message = str((err.get("json") or err).get("message") or err)
            last_error = RuntimeError(f"EarnLynx {path} failed: {message or r.status_code}")
            # Wrong/missing input shape: try the next form. Auth errors stop immediately.
            if r.status_code in (400, 404) or "input" in message.lower():
                continue
            raise last_error
        r.raise_for_status()
        data = payload.get("result", payload) if isinstance(payload, dict) else payload
        if isinstance(data, dict) and "data" in data:
            data = data["data"]
        if isinstance(data, dict) and "json" in data:
            data = data["json"]
        return data
    if last_error:
        raise last_error
    raise RuntimeError(f"EarnLynx {path} failed")


def earnlynx_configured():
    cookie = os.environ.get("EARNLYNX_SESSION_COOKIE", "").strip()
    email = os.environ.get("EARNLYNX_EMAIL", "").strip()
    password = os.environ.get("EARNLYNX_PASSWORD", "").strip()
    return bool(cookie or (email and password))


def earnlynx_session():
    """Log into EarnLynx. Needs EARNLYNX_SESSION_COOKIE or email + password."""
    session = requests.Session()
    session.headers.update({
        "User-Agent": EARNLYNX_UA,
        "Accept": "application/json",
        "Origin": "https://earnlynx.com",
        "Referer": "https://earnlynx.com/sign-in",
    })
    cookie = os.environ.get("EARNLYNX_SESSION_COOKIE", "").strip()
    email = os.environ.get("EARNLYNX_EMAIL", "").strip()
    password = os.environ.get("EARNLYNX_PASSWORD", "").strip()
    if cookie:
        if "=" in cookie:
            session.headers["Cookie"] = cookie
        else:
            for name in EARNLYNX_COOKIE_NAMES:
                session.cookies.set(name, cookie, domain="earnlynx.com", path="/")
    elif email and password:
        r = session.post("https://earnlynx.com/api/auth/sign-in/email",
                         json={"email": email, "password": password}, timeout=90)
        if r.status_code >= 400:
            raise RuntimeError("EarnLynx email/password login failed")
        token = None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if isinstance(body, dict):
            token = body.get("token")
        if token and not any(session.cookies.get(name) for name in EARNLYNX_COOKIE_NAMES):
            for name in EARNLYNX_COOKIE_NAMES:
                session.cookies.set(name, token, domain="earnlynx.com", path="/")
    else:
        raise RuntimeError("EarnLynx needs EARNLYNX_EMAIL and EARNLYNX_PASSWORD, "
                           "or EARNLYNX_SESSION_COOKIE")
    check = session.get("https://earnlynx.com/api/auth/get-session", timeout=90)
    check.raise_for_status()
    try:
        info = check.json()
    except ValueError:
        info = None
    if not info:
        raise RuntimeError("EarnLynx session was not accepted")
    return session


def earnlynx(pages):
    session = earnlynx_session()
    tasks = _earnlynx_list(_earnlynx_trpc(session, "task.list"),
                           "tasks", "items", "data", "offers")
    walls = _earnlynx_list(_earnlynx_trpc(session, "wallOffer.list"),
                           "wallOffers", "offers", "items", "data")
    items = []
    for task in tasks:
        row = dict(task)
        row["_kind"] = "task"
        row.setdefault("provider", "earnlynx")
        items.append(row)
    for offer in walls:
        row = dict(offer)
        row["_kind"] = "wall"
        items.append(row)
    return {"tasks": tasks, "wallOffers": walls}, items


def normalize(site, o):
    n = dict(site=site, id=None, name=None, payout_usd=None, cost=None,
             category=None, devices=[], countries=None, tracking_time=None, url=None)
    if site == "sparkvey":
        n.update(id=str(o["offerID"]), name=o.get("name"),
                 payout_usd=money(o.get("totalReward"), 1000),
                 devices=o.get("operatingSystem") or [],
                 url=f"https://sparkvey.com/tasks?offer={enc(o['offerID'])}")
    elif site == "rewardflow":
        reward = o.get("manual_reward_flows") or o.get("reward_flows") or 0
        n.update(id=str(o["id"]), name=o.get("name"), payout_usd=money(reward, 1000),
                 category=o.get("category"), devices=o.get("devices") or [],
                 countries=o.get("countries"),
                 created_at=o.get("created_at"),
                 url=f"https://rewardflow.me/tasks?modal=task&task-id={enc(o['id'])}")
    elif site == "earnquid":
        provider, oid = o["provider"], o["offerId"]
        tracking = {}
        if o.get("hold") is not None:
            tracking["hold_days"] = o["hold"].get("days")
            if o["hold"].get("mixed"):
                tracking["mixed_hold"] = True
        if o.get("creditTime"):
            tracking["median_credit_seconds"] = o["creditTime"].get("medianSeconds")
        n.update(id=f"{provider}:{oid}", name=o.get("offerName"),
                 payout_usd=money(o.get("payoutCents"), 100),
                 category=o.get("category"), devices=o.get("devices") or [],
                 tracking_time=tracking or None,
                 url=f"https://earnquid.com/o/{enc(provider)}/{enc(oid)}")
    elif site == "cashinstyle":
        n.update(id=str(o["id"]), name=o.get("display_name"),
                 payout_usd=money(o.get("value")), category=o.get("categories") or [],
                 devices=o.get("device_types") or [], created_at=o.get("created_ts"),
                 url=f"https://cashinstyle.com/walls/offers/{enc(o['id'])}")
    elif site == "bitrewards":
        n.update(id=str(o["id"]), name=o.get("name"),
                 payout_usd=money(o.get("reward"), 1000),
                 category=o.get("category"), devices=o.get("devices") or [],
                 url=f"https://bitrewards.gg/offers?modal=offer&offer-id={enc(o['id'])}")
    elif site == "earnlynx":
        kind = o.get("_kind") or ("wall" if o.get("provider") not in (None, "", "earnlynx") else "task")
        provider = o.get("provider") or "earnlynx"
        countries = o.get("countries")
        if isinstance(countries, str):
            countries = [countries]
        if countries is None and o.get("country"):
            countries = [o.get("country")]
        n.update(id=f"{kind}:{provider}:{o['id']}", name=o.get("name"),
                 payout_usd=money(o.get("reward"), 1000),  # 1,000 points = $1
                 category=o.get("category") or o.get("categories"),
                 devices=o.get("devices") or [],
                 countries=countries,
                 url="https://earnlynx.com/dashboard/tasks")
    description = o.get("description")
    if site == "earnlynx" and o.get("instructions"):
        description = "\n".join(part for part in (description, o.get("instructions")) if part)
    n["description"] = description
    if o.get("provider"):
        n["provider"] = o["provider"]
    return n


FETCHERS = {
    "sparkvey": sparkvey, "rewardflow": rewardflow, "earnquid": earnquid,
    "cashinstyle": cashinstyle, "bitrewards": bitrewards, "earnlynx": earnlynx,
}


def fetch_site(site, pages=1, save_samples=False):
    data, items = FETCHERS[site](pages)
    if save_samples:
        # Prefer two small samples with different country availability when possible.
        chosen = items[:2]
        if site == "earnlynx":
            task = next((o for o in items if o.get("_kind") == "task"), None)
            wall = next((o for o in items if o.get("_kind") == "wall"), None)
            chosen = [o for o in (task, wall) if o is not None] or items[:2]
        if site == "rewardflow":
            ca = next((o for o in items if 1 < len(o.get("countries") or []) <= 10
                       and "CA" in o["countries"]), None)
            if ca is not None:
                us = next((o for o in items if o.get("countries") == ["US"]), items[0])
                chosen = [us, ca]
        chosen = copy.deepcopy(chosen)
        for o in chosen:
            # Affiliate start links contain publisher identifiers; keep site links instead.
            for k in ("click_url", "signed_url", "tracking_link", "link"):
                o.pop(k, None)
            for k, v in list(o.items()):
                if isinstance(v, str) and len(v) > 300 and k not in ("image", "image_url", "imageUrl", "iconUrl", "providerIcon"):
                    o[k] = v[:300] + "…"
            if isinstance(o.get("events"), list):
                o["events"] = o["events"][:2]
            if isinstance(o.get("steps"), list):
                o["steps"] = o["steps"][:2]
        if site == "sparkvey":
            sample = {"success": True, "data": chosen}
        elif site == "rewardflow":
            sample = {"offers": chosen, "country": data.get("country"), "_version": data.get("_version")}
        elif site == "earnquid":
            sample = chosen
        elif site == "cashinstyle":
            sample = {"not_started_offers_list": chosen}
        elif site == "earnlynx":
            sample = {
                "tasks": [o for o in chosen if o.get("_kind") == "task"],
                "wallOffers": [o for o in chosen if o.get("_kind") == "wall"],
            }
            if not sample["tasks"] and not sample["wallOffers"]:
                sample = {"tasks": chosen, "wallOffers": []}
        else:
            sample = {"result": {"data": {"json": {
                "offers": chosen, "count": data["result"]["data"]["json"]["count"]}}}}
        path = Path(__file__).resolve().parent / f"{site}-sample.json"
        path.write_text(json.dumps(sample, indent=2, ensure_ascii=False) + "\n")
    return [normalize(site, o) for o in items]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=1,
                        help="pages for Sparkvey and BitRewards (default: 1)")
    parser.add_argument("--save-samples", action="store_true", help="write small raw JSON samples")
    parser.add_argument("--all", action="store_true", help="print every normalized offer as JSON")
    args = parser.parse_args()
    if args.pages < 1:
        parser.error("--pages must be at least 1")

    def run(site):
        try:
            return site, fetch_site(site, args.pages, args.save_samples), None
        except Exception as e:
            return site, [], str(e)

    failed = False
    results = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for site, offers, error in pool.map(run, FETCHERS):
            results[site] = offers
            if error:
                failed = True
                print(f"{site}: ERROR: {error}", file=sys.stderr)
            elif not args.all:
                print(f"{site}: {len(offers)} offers")
                samples = offers[:2]
                if site == "rewardflow":
                    multi = next((o for o in offers if o["countries"] and len(o["countries"]) > 1), None)
                    if multi and offers and multi is not offers[0]:
                        samples = [offers[0], multi]
                for o in samples:
                    shown = dict(o)
                    for field, limit in (("description", 140),):
                        if shown.get(field) and len(shown[field]) > limit:
                            shown[field] = shown[field][:limit] + "…"
                    print(json.dumps(shown, ensure_ascii=False))
    if args.all:
        print(json.dumps(results, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
