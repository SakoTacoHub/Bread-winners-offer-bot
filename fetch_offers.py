#!/usr/bin/env python3
"""Read public, logged-out offer lists. Requires only: pip install requests."""
import argparse
import copy
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests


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
    n["description"] = o.get("description")
    if o.get("provider"):
        n["provider"] = o["provider"]
    return n


FETCHERS = {
    "sparkvey": sparkvey, "rewardflow": rewardflow, "earnquid": earnquid,
    "cashinstyle": cashinstyle, "bitrewards": bitrewards,
}


def fetch_site(site, pages=1, save_samples=False):
    data, items = FETCHERS[site](pages)
    if save_samples:
        # Prefer two small samples with different country availability when possible.
        chosen = items[:2]
        if site == "rewardflow":
            ca = next((o for o in items if 1 < len(o.get("countries") or []) <= 10
                       and "CA" in o["countries"]), None)
            if ca is not None:
                us = next((o for o in items if o.get("countries") == ["US"]), items[0])
                chosen = [us, ca]
        chosen = copy.deepcopy(chosen)
        for o in chosen:
            # Affiliate start links contain publisher identifiers; keep site links instead.
            for k in ("click_url", "signed_url", "tracking_link"):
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
    with ThreadPoolExecutor(max_workers=5) as pool:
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
