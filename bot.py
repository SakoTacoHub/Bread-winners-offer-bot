import json, os, re, time, requests
from fetch_offers import fetch_site

SITES = {"sparkvey": "Sparkvey", "rewardflow": "RewardFlow", "earnquid": "EarnQuid",
         "cashinstyle": "CashInStyle", "bitrewards": "BitRewards"}
ALL_PAGES = 1000  # fetch_offers stops by itself at the last page

TYPES = [("CASINO", r"casino|sweeps|slots?\b|bingo|poker|wager|\bbet\b|betting|sportsbook|case opening|\bcases?\b|"
                  r"bluegem|cases\.gg|acebet|rustclash|clash\.gg|csgoroll|hellcase|stake\.|roobet|rollbit|gamdom"),
         ("SUBSCRIPTION", r"subscri|trial"),
         ("GAMES", r"\bgames?\b|reach level|\blevel \d"),
         ("FINANCIAL", r"bank|invest|credit|loan|crypto|trading|deposit|money|saving|card\b|cash advance|"
                  r"sofi|chime|yendo|ark7|stash|acorns|robinhood|webull|moomoo|public\.com|m1 finance|betterment|"
                  r"kikoff|self financial|credit karma|experian|dave\b|brigit|empower|albert|varo|current\b|"
                  r"cash app|paypal|venmo|upgrade|mission lane|possible finance|grow credit|coinbase|kraken|"
                  r"uphold|crypto\.com|gemini|wealthfront|fundrise|masterworks|bilt|aspiration|one finance|step\b")]

def route(o):
    # Sparkvey has no category, so its description is used instead
    text = f"{o['category'] or o.get('description') or ''} {o['name']}".lower()
    codes = o["countries"] or []
    codes = [str(c).upper() for c in codes]
    canada = "CA" in codes
    wide = canada or len(codes) > 1 or bool(re.search(r"worldwide|multi.?geo|global", o["name"], re.I))
    # Canada / worldwide offers always go to Global first (user decision Dec 31)
    kind = "GLOBAL" if wide else next((k for k, rx in TYPES if re.search(rx, text)), "US")
    return "HOOK_" + kind, wide, canada

def cost(name):
    m = re.search(r"(?:deposit|purchase|spend)\D{0,10}?\$\s?[\d,.]*\d\+?|"
                  r"\$\s?[\d,.]*\d\+?[^$]{0,20}?(?:deposit|purchase|trial|subscription|plan)", name, re.I)
    return m[0] if m else "See offer"

def tracking(o):
    t = o["tracking_time"] or {}
    parts = []
    secs = t.get("median_credit_seconds")
    if secs is not None:
        parts.append(f"usually {secs / 3600:.1f} h" if secs >= 3600 else f"usually {max(1, round(secs / 60))} min")
    if t.get("hold_days"):
        parts.append(f"{t['hold_days']}-day hold" + (" (varies)" if t.get("mixed_hold") else ""))
    return ", ".join(parts) or "See offer"

KYC_WORD = r"\bkyc\b|verify (your )?(id|identity)|id verification|identity verification|selfie|\bssn\b"
KYC_LATE = r"withdraw|redeem|redemption|cash ?out|payout|prize"
KYC_EARLY = r"register|sign ?up|signup|open (an )?account|apply|approv|first deposit|onboard"

def kyc_label(o):
    """Say when ID is checked. Uses the offer's own words first; otherwise the usual rule for that kind of offer."""
    text = f"{o['category'] or ''} {o.get('description') or ''} {o['name']}".lower()
    casino = re.search(dict(TYPES)["CASINO"], text)
    fin = re.search(dict(TYPES)["FINANCIAL"].replace("deposit|", "").replace("money|", ""), text)
    m = re.search(KYC_WORD, text)
    if m:
        near = text[max(0, m.start() - 40): m.end() + 40]
        if re.search(KYC_LATE, near):
            return "KYC to withdraw"
        if re.search(KYC_EARLY, near) or fin:
            return "KYC at signup"
        return "KYC to withdraw (usual for casinos)" if casino else "KYC required (offer says so)"
    if casino:
        return "KYC to withdraw (usual for casinos/sweeps)"
    if fin:
        return "KYC at signup (ID check to open the account)"
    return None

def message(site, o):
    hook, wide, _ = route(o)
    lines = [f"🎯 {o['name']}", f"🌐 {SITES[site]} " + ("🌍🇨🇦" if wide else "🇺🇸"),
             f"💰 ${o['payout_usd']:,.2f}", f"💳 {cost(o['name'])}", f"⏱️ {tracking(o)}"] + ([f"🪪 {kyc_label(o)}"] if kyc_label(o) else []) + [
             f"🔗 {o['url']}", "✅ React if it paid you", "🔁 Reversed? Report it in #reversal-reports"]
    if hook == "HOOK_CASINO":
        lines.append("⚠️ Adults only. Check your state's rules.")
    return "\n".join(lines)

def send(hook, text):
    r = requests.post(os.environ[hook], timeout=30,
                      json={"content": text[:2000], "allowed_mentions": {"parse": []}})
    r.raise_for_status()
    time.sleep(2)

def save(seen):
    with open("seen.json", "w") as f:
        json.dump(seen, f)

def main():
    try:
        with open("seen.json") as f:
            seen = json.load(f)
    except FileNotFoundError:
        seen = {}
    new = []
    for key, name in SITES.items():
        try:
            offers = fetch_site(key, ALL_PAGES)
            if not offers:
                raise RuntimeError("empty list")
        except Exception as e:
            print(key, "failed:", type(e).__name__)
            if os.environ.get("WEBHOOK_STAFF"):
                try:
                    send("WEBHOOK_STAFF", f"⚠️ {name}: offer fetch failed ({type(e).__name__})")
                except Exception:
                    print("staff webhook failed")
            continue
        if key not in seen:  # first successful run: record only
            seen[key] = [o["id"] for o in offers]
            print(f"{key}: saved {len(offers)} without posting")
            continue
        known = set(seen[key])
        new += [(key, o) for o in offers if o["id"] not in known and (o["payout_usd"] or 0) >= 5]
    save(seen)
    count = {}
    new.sort(key=lambda n: (route(n[1])[2], n[1]["payout_usd"]), reverse=True)  # Canada first, then payout
    for key, o in new:
        hook = route(o)[0]
        if count.get(hook, 0) >= 3 or not os.environ.get(hook):
            continue  # stays unseen for a later run
        try:
            send(hook, message(key, o))
        except Exception as e:
            print(hook, "post failed:", type(e).__name__)
            continue
        count[hook] = count.get(hook, 0) + 1
        seen[key].append(o["id"])
        save(seen)

if __name__ == "__main__":
    main()
