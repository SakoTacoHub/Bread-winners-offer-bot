#!/usr/bin/env python3
"""Read offer lists from supported GPT sites. Requires only: pip install requests.

Most sites expose a public, logged-out list. EarnLynx, Arc Rewards, and CashTask
need a login: set SITE_EMAIL and SITE_PASSWORD, or SITE_SESSION_COOKIE.
"""
import argparse
import copy
import json
import os
import re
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


def site_auth_configured(prefix):
    cookie = os.environ.get(f"{prefix}_SESSION_COOKIE", "").strip()
    email = os.environ.get(f"{prefix}_EMAIL", "").strip()
    password = os.environ.get(f"{prefix}_PASSWORD", "").strip()
    return bool(cookie or (email and password))


def _apply_cookie(session, cookie, domain, names=()):
    if "=" in cookie:
        session.headers["Cookie"] = cookie
        return
    for name in names or ("session",):
        session.cookies.set(name, cookie, domain=domain, path="/")


def cashinly(pages):
    """Public Cashinly catalog from the site's Supabase offers table."""
    key = "sb_publishable_RvJxfw8KfbLCxX4kbcwX9A_3NV-Aqce"
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    r = requests.get(
        "https://vqzxzthalwbfjmvnzfbc.supabase.co/rest/v1/offers",
        params={"select": "*", "active": "eq.true"},
        headers=headers, timeout=90)
    r.raise_for_status()
    items = r.json()
    if not isinstance(items, list):
        raise RuntimeError("Cashinly returned an unexpected offer list")
    return {"offers": items}, items


def gemsloot(pages):
    """Public Gemsloot offer list. Points are already USD."""
    items, seen = [], set()
    page = 0
    while page < max(pages, 1) * 200:
        r = requests.post(
            "https://gemsloot.com/_api/offer/list",
            json={"search": [], "filter": "epc", "categorie": "all",
                  "os": [], "page": page, "provider": []},
            headers={"User-Agent": EARNLYNX_UA, "Accept": "application/json",
                     "Origin": "https://gemsloot.com",
                     "Referer": "https://gemsloot.com/earn/all"},
            timeout=90)
        r.raise_for_status()
        data = r.json()
        if data.get("err"):
            raise RuntimeError(f"Gemsloot offer list failed: {data.get('err')}")
        batch = data.get("offers") or []
        new = 0
        for offer in batch:
            ident = str(offer.get("id"))
            if ident not in seen:
                seen.add(ident)
                items.append(offer)
                new += 1
        if not batch or not new:
            break
        page += 1
    return {"offers": items}, items


def earnflow(pages):
    """Public EarnFlow offers. Reward is the sum of step coins; 1,000 coins = $1."""
    key = "sb_publishable_R1lzDx75IY-7SnBPJrWdXQ_SRQrku-g"
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    select = ("id,provider_id,name,description,category,casino,devices,countries,"
              "countries_mode,hold_days,reward,offer_steps(reward,label),"
              "providers!offers_provider_id_fkey(name)")
    items, offset, page_size = [], 0, 500
    while True:
        r = requests.get(
            "https://ivfgjrarikkqynvyrfoj.supabase.co/rest/v1/offers",
            params={"select": select, "enabled": "eq.true"},
            headers={**headers, "Range": f"{offset}-{offset + page_size - 1}"},
            timeout=90)
        r.raise_for_status()
        batch = r.json()
        if not isinstance(batch, list):
            raise RuntimeError("EarnFlow returned an unexpected offer list")
        items.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return {"offers": items}, items


def earnit(pages):
    """Public EarnIt task catalog. Rewards are in cents."""
    items, page = [], 1
    while True:
        r = requests.get(
            "https://api.earnit.gg/v1/tasks",
            params={"page": page, "pageSize": 100},
            headers={"User-Agent": EARNLYNX_UA, "Accept": "application/json"},
            timeout=90)
        r.raise_for_status()
        data = r.json()
        batch = data.get("data") or []
        items.extend(batch)
        meta = data.get("meta") or {}
        if not batch or page >= int(meta.get("pageCount") or page):
            break
        page += 1
    return data, items


def arcrewards_configured():
    return site_auth_configured("ARCREWARDS")


def arcrewards_session():
    session = requests.Session()
    session.headers.update({
        "User-Agent": EARNLYNX_UA,
        "Accept": "application/json",
        "Origin": "https://arcrewards.net",
        "Referer": "https://arcrewards.net/signin",
    })
    cookie = os.environ.get("ARCREWARDS_SESSION_COOKIE", "").strip()
    email = os.environ.get("ARCREWARDS_EMAIL", "").strip()
    password = os.environ.get("ARCREWARDS_PASSWORD", "").strip()
    if cookie:
        if "=" in cookie:
            session.headers["Cookie"] = cookie
        else:
            session.headers["Cookie"] = f"session={cookie}"
    elif email and password:
        r = session.post(
            "https://api.arcrewards.net/auth/signin",
            json={"email": email, "password": password},
            timeout=90)
        if r.status_code >= 400:
            detail = ""
            try:
                detail = (r.json() or {}).get("error") or ""
            except ValueError:
                detail = r.text[:120]
            raise RuntimeError(
                "Arc Rewards email/password login failed"
                + (f" ({detail})" if detail else "")
                + ". If the site asks for a captcha, set ARCREWARDS_SESSION_COOKIE.")
    else:
        raise RuntimeError("Arc Rewards needs ARCREWARDS_EMAIL and ARCREWARDS_PASSWORD, "
                           "or ARCREWARDS_SESSION_COOKIE")
    me = session.get("https://api.arcrewards.net/auth/me", timeout=90)
    if me.status_code >= 400:
        raise RuntimeError("Arc Rewards session was not accepted")
    return session


def _arc_offers(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("offers", "items", "data", "arcscaleOffers"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise RuntimeError("Arc Rewards returned an unexpected offer list")


def arcrewards(pages):
    session = arcrewards_session()
    items, seen = [], set()
    for path in ("/account/offers", "/account/arcscale-offers"):
        r = session.get("https://api.arcrewards.net" + path, timeout=90)
        if r.status_code == 404:
            continue
        r.raise_for_status()
        for offer in _arc_offers(r.json()):
            ident = str(offer.get("id") or offer.get("offerId") or offer.get("slug") or "")
            if ident and ident not in seen:
                seen.add(ident)
                items.append(offer)
    if not items:
        raise RuntimeError("Arc Rewards returned no offers")
    return {"offers": items}, items


def cashtask_configured():
    return site_auth_configured("CASHTASK")


def _cashtask_action_id(session):
    html = session.get("https://cashtask.net/auth/signin", timeout=90).text
    scripts = re.findall(r"/_next/static/chunks/[^\"']+\.js", html)
    for src in scripts:
        js = session.get("https://cashtask.net" + src, timeout=90).text
        if "createServerReference" not in js:
            continue
        if "password" in js and "email" in js:
            match = re.search(r'createServerReference\)\("([0-9a-f]+)"', js)
            if match:
                return match.group(1)
    # The sign-in action is also shipped in a shared chunk on current deploys.
    js = session.get("https://cashtask.net/_next/static/chunks/dbb7368d62d5fca5.js", timeout=90).text
    match = re.search(r'createServerReference\)\("([0-9a-f]+)"', js)
    if match and "INVALID_CREDENTIALS" in js:
        return match.group(1)
    raise RuntimeError("CashTask login action was not found")


def cashtask_session():
    session = requests.Session()
    session.headers.update({
        "User-Agent": EARNLYNX_UA,
        "Origin": "https://cashtask.net",
        "Referer": "https://cashtask.net/auth/signin",
    })
    cookie = os.environ.get("CASHTASK_SESSION_COOKIE", "").strip()
    email = os.environ.get("CASHTASK_EMAIL", "").strip()
    password = os.environ.get("CASHTASK_PASSWORD", "").strip()
    if cookie:
        if "=" in cookie:
            session.headers["Cookie"] = cookie
        else:
            session.cookies.set("__Secure-authjs.session-token", cookie,
                                domain="cashtask.net", path="/")
    elif email and password:
        action = _cashtask_action_id(session)
        r = session.post(
            "https://cashtask.net/auth/signin",
            data=json.dumps([{"email": email, "password": password}]),
            headers={
                "Accept": "text/x-component",
                "Content-Type": "text/plain;charset=UTF-8",
                "Next-Action": action,
            },
            timeout=90)
        if r.status_code >= 400 or "INVALID_CREDENTIALS" in r.text or "Invalid credentials" in r.text:
            raise RuntimeError("CashTask email/password login failed")
    else:
        raise RuntimeError("CashTask needs CASHTASK_EMAIL and CASHTASK_PASSWORD, "
                           "or CASHTASK_SESSION_COOKIE")
    check = session.get("https://cashtask.net/api/auth/session", timeout=90)
    check.raise_for_status()
    try:
        info = check.json()
    except ValueError:
        info = None
    if not info:
        raise RuntimeError("CashTask session was not accepted")
    return session


def _cashtask_offers_from_text(text):
    found, seen = [], set()
    for match in re.finditer(r'\{[^{}]*"reward"\s*:\s*-?\d+(?:\.\d+)?[^{}]*\}', text):
        raw = match.group(0)
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        ident = obj.get("id")
        if ident and obj.get("name") and ident not in seen:
            seen.add(ident)
            found.append(obj)
    return found


def cashtask(pages):
    session = cashtask_session()
    items = []
    for path in ("/api/trpc/offers.list", "/api/trpc/offer.list", "/api/offers"):
        r = session.get("https://cashtask.net" + path, timeout=90)
        if r.status_code >= 400:
            continue
        try:
            payload = r.json()
        except ValueError:
            continue
        if isinstance(payload, list) and payload and isinstance(payload[0], dict) and payload[0].get("result"):
            payload = payload[0]["result"].get("data", {})
            if isinstance(payload, dict) and "json" in payload:
                payload = payload["json"]
        if isinstance(payload, dict):
            payload = payload.get("offers") or payload.get("data") or payload.get("items") or []
        if isinstance(payload, list) and payload:
            items = payload
            break
    if not items:
        r = session.get("https://cashtask.net/dashboard/offers",
                        headers={"RSC": "1", "Accept": "text/x-component"}, timeout=90)
        r.raise_for_status()
        items = _cashtask_offers_from_text(r.text)
    if not items:
        r = session.get("https://cashtask.net/dashboard/offers", timeout=90)
        r.raise_for_status()
        items = _cashtask_offers_from_text(r.text)
    if not items:
        raise RuntimeError("CashTask returned no offers")
    return {"offers": items}, items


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
    elif site == "cashinly":
        n.update(id=str(o["id"]), name=o.get("title") or o.get("name"),
                 payout_usd=money(o.get("payout_coins"), 1000),  # 1,000 coins = $1
                 category=o.get("type"),
                 url="https://cashinly.org/tasks")
    elif site == "gemsloot":
        cats = o.get("category") or {}
        category = list(cats) if isinstance(cats, dict) else cats
        devices = list(o.get("os") or {}) if isinstance(o.get("os"), dict) else (o.get("os") or [])
        n.update(id=str(o["id"]), name=o.get("name"),
                 payout_usd=money(o.get("points")),  # Gemsloot points are USD
                 category=category, devices=devices,
                 url=f"https://gemsloot.com/earn?modal=offer_3&name={enc(o['id'])}")
    elif site == "earnflow":
        steps = o.get("offer_steps") or []
        coins = o.get("reward") or sum((step.get("reward") or 0) for step in steps)
        countries = o.get("countries")
        if o.get("countries_mode") == "deny":
            countries = None
        provider = ((o.get("providers") or {}).get("name") if isinstance(o.get("providers"), dict)
                    else o.get("provider_id"))
        n.update(id=str(o["id"]), name=o.get("name"),
                 payout_usd=money(coins, 1000),  # 1,000 coins = $1
                 category=o.get("category") or ("casino" if o.get("casino") else None),
                 devices=o.get("devices") or [],
                 countries=countries,
                 url=f"https://earnflow.gg/earn?offer={enc(o['id'])}")
        if provider:
            o = dict(o, provider=provider)
    elif site == "earnit":
        reward = o.get("boostedTotalRewardAmount") or o.get("totalRewardAmount")
        regions = o.get("regions") or {}
        countries = regions.get("countryCodes") if isinstance(regions, dict) else None
        if isinstance(regions, dict) and regions.get("isGlobal"):
            countries = countries or ["US", "CA"]
        provider = ((o.get("provider") or {}).get("slug") if isinstance(o.get("provider"), dict)
                    else o.get("provider"))
        n.update(id=str(o["id"]), name=o.get("name"),
                 payout_usd=money(reward, 1000),  # 1,000 reward units = $1
                 category=o.get("category"),
                 devices=o.get("devices") or o.get("platforms") or [],
                 countries=countries,
                 url=f"https://earnit.gg/earn?modal=task&id={enc(o['id'])}")
        if provider:
            o = dict(o, provider=provider)
    elif site == "arcrewards":
        payout = o.get("payoutUsd")
        if payout is None:
            payout = o.get("amountUsd")
        if payout is None:
            payout = o.get("rewardUsd")
        n.update(id=str(o.get("id") or o.get("offerId")),
                 name=o.get("title") or o.get("name"),
                 payout_usd=money(payout),
                 category=o.get("category"),
                 devices=o.get("devices") or [],
                 countries=o.get("countries"),
                 url="https://arcrewards.net/earn")
    elif site == "cashtask":
        n.update(id=str(o["id"]), name=o.get("name"),
                 payout_usd=money(o.get("reward"), 1000),  # 1,000 points = $1
                 category=o.get("category"),
                 devices=o.get("devices") or [],
                 countries=o.get("countries"),
                 url="https://cashtask.net/dashboard/offers")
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
    "cashinly": cashinly, "gemsloot": gemsloot, "earnflow": earnflow,
    "earnit": earnit, "arcrewards": arcrewards, "cashtask": cashtask,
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
        elif site == "bitrewards":
            sample = {"result": {"data": {"json": {
                "offers": chosen, "count": data["result"]["data"]["json"]["count"]}}}}
        else:
            sample = {"offers": chosen}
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
    with ThreadPoolExecutor(max_workers=8) as pool:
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
