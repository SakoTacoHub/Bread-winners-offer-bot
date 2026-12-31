import json, os, re, time, unicodedata, requests
from datetime import datetime, timezone
from fetch_offers import fetch_site

SITES = {"sparkvey": "Sparkvey", "rewardflow": "RewardFlow", "earnquid": "EarnQuid",
         "cashinstyle": "CashInStyle", "bitrewards": "BitRewards"}
ALL_PAGES = 1000  # fetch_offers stops by itself at the last page

TYPES = [("CASINO", r"casino|sweeps|slots?\b|bingo|poker|wager|\bbet\b|betting|sportsbook|case opening|\bcases?\b|"
                  r"bluegem|cases\.gg|acebet|rustclash|clash\.gg|csgoroll|hellcase|stake\.|roobet|rollbit|gamdom|"
                  r"solitaire|pool\s*payday|blackout|21\s*blitz|cash[\s-]*games?|skill[\s-]*(?:based[\s-]*)?games?|"
                  r"win real (?:money|cash)"),
         ("SUBSCRIPTION", r"subscri|trial"),
         ("GAMES", r"\bgames?\b|reach level|\blevel \d"),
         ("FINANCIAL", r"bank|invest|credit|loan|crypto|trading|deposit|money|saving|\b(?:credit|debit|prepaid|secured|charge|banking|payment|virtual|visa|mastercard)[\s-]+cards?\b|cash advance|"
                  r"sofi|chime|yendo|futurecard|ark7|stash|acorns|robinhood|webull|moomoo|public\.com|m1 finance|betterment|"
                  r"kikoff|self financial|credit karma|experian|dave\b|brigit|empower|albert|varo|current\b|"
                  r"cash app|paypal|venmo|upgrade|mission lane|possible finance|grow credit|coinbase|kraken|"
                  r"uphold|crypto\.com|gemini|wealthfront|fundrise|masterworks|bilt|aspiration|one finance|step\b")]

# Sites checked on Dec 31, 2026: users can withdraw cash, redeemable prizes, or skins.
# Add a casino here only after checking that users can actually withdraw.
VERIFIED_CASINOS = {
    "Stake.us": ["stake.us"],
    "Chumba Casino": ["chumba casino", "chumba", "chumbacasino.com"],
    "LuckyLand Slots": ["luckyland slots", "luckyland", "luckyland casino"],
    "Pulsz": ["pulsz", "pulsz casino", "pulsz.com"],
    "WOW Vegas": ["wow vegas", "wowvegas.com"],
    "McLuck": ["mcluck", "mcluck.com"],
    "High 5 Casino": ["high 5 casino", "high5casino.com"],
    "Crown Coins": ["crown coins", "crowncoins casino", "crowncoins.com"],
    "Fortune Coins": ["fortune coins", "fortunecoins.com"],
    "Modo": ["modo", "modo.us", "modo casino"],
    "Zula Casino": ["zula casino", "zula", "zulacasino.com"],
    "Hello Millions": ["hello millions", "hellomillions.com"],
    "Sportzino": ["sportzino", "sportzino.com"],
    "Spree": ["spree", "spree.com", "spree casino"],
    "BlueGem": ["bluegem", "bluegem.gg"],
    "Cases.gg": ["cases.gg"],
    "Acebet": ["acebet", "acebet.com"],
    "RustClash": ["rustclash", "rustclash.com"],
    "CSGORoll": ["csgoroll", "csgoroll.com"],
    "SplashCoins": ["splashcoins", "splash coins", "splashcoins.com"],
    "Lucky Bunny": ["lucky bunny", "luckybunny", "luckybunny.fun"],
}
POSTED_FILE = "posted-messages.json"

def normalize_name(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()

def verified_casino(o):
    """Match the brand at the start of the offer title, ignoring case, spacing and punctuation."""
    name = str(o.get("name") or "")
    normalized = normalize_name(name)
    if re.search(r"\b(fake|clone|unofficial)\b", normalized):
        return None
    normalized = re.sub(r"^(?:(?:us|usa|ca|canada|worldwide|global|ios|android|desktop|web|new|join|play|download)\s+)+", "", normalized)
    if normalized in ('high 5', 'high5'):
        return 'High 5 Casino'
    tokens = normalized.split()
    for brand, aliases in VERIFIED_CASINOS.items():
        for alias in sorted(aliases, key=lambda a: len(a.replace(" ", "")), reverse=True):
            target = normalize_name(alias).replace(" ", "")
            joined = ""
            for token in tokens:
                joined += token
                if joined == target:
                    # Reject lookalike domains such as bluegem.example.
                    domains = re.findall(r"[a-z0-9-]+\.([a-z]{2,})\b", name.casefold())
                    allowed = {a.split(".", 1)[1] for a in aliases if "." in a}
                    if any(d not in allowed for d in domains):
                        return None
                    return brand
                if not target.startswith(joined):
                    break
    return None

def is_casino(o):
    text = f"{o['category'] or ''} {o.get('description') or ''} {o['name']}".lower()
    return bool(verified_casino(o) or re.search(dict(TYPES)["CASINO"], text))

def route(o):
    # Sparkvey has no category, so its description is used instead
    text = f"{o['category'] or o.get('description') or ''} {o['name']}".lower()
    codes = o["countries"] or []
    codes = [str(c).upper() for c in codes]
    canada = "CA" in codes
    wide = canada or len(codes) > 1 or bool(re.search(r"worldwide|multi.?geo|global", o["name"], re.I))
    # Canada / worldwide offers always go to Global first (user decision Dec 31)
    if wide:
        kind = "GLOBAL"
    elif is_casino(o):
        kind = "CASINO"
    else:
        kind = next((k for k, rx in TYPES if re.search(rx, text)), "US")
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
    casino = is_casino(o)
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
             f"💰 ${o['payout_usd']:,.2f}", f"💳 {cost(o['name'])}", f"⏱️ {tracking(o)}"] + ([f"🪪 {kyc_label(o)}"] if kyc_label(o) else []) + (["✅ Verified casino: real withdrawals"] if verified_casino(o) else []) + [
             f"🔗 {o['url']}", "✅ React if it paid you", "🔁 Reversed? Report it in #reversal-reports"]
    if hook == "HOOK_CASINO" or is_casino(o):
        lines.append("⚠️ Adults only. Check your state's rules.")
    return "\n".join(lines)

def staff_message(site, o):
    return "\n".join([
        "Unverified casino offer, check before posting",
        f"Name: {o['name']}",
        f"Site: {SITES[site]}",
        f"Payout: ${o['payout_usd']:,.2f}",
        f"URL: {o['url']}",
    ])

def send(hook, text, site=None, o=None):
    r = requests.post(os.environ[hook], params={"wait": "true"}, timeout=30,
                      json={"content": text[:2000], "allowed_mentions": {"parse": []}})
    r.raise_for_status()
    try:
        data = r.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    record = {
        "hook": hook,
        "message_id": data.get("id"),
        "channel_id": data.get("channel_id"),
        "site": site,
        "offer_id": o.get("id") if o else None,
        "name": o.get("name") if o else None,
        "posted_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with open(POSTED_FILE) as f:
            posted = json.load(f)
    except FileNotFoundError:
        posted = []
    posted.append(record)
    with open(POSTED_FILE + ".tmp", "w") as f:
        json.dump(posted, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(POSTED_FILE + ".tmp", POSTED_FILE)
    print(f"Posted {hook}: {record['name'] or 'staff alert'} (message ID: {record['message_id'] or 'unavailable'})")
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
    failed = 0
    deferred = 0
    new.sort(key=lambda n: (route(n[1])[2], n[1]["payout_usd"]), reverse=True)  # Canada first, then payout
    for key, o in new:
        if o["id"] in seen[key]:
            continue
        hook = route(o)[0]
        unverified = is_casino(o) and not verified_casino(o)
        if unverified:
            hook = "WEBHOOK_STAFF"
        limit = 1 if hook == "WEBHOOK_STAFF" else 3  # unverified alerts: one per run (user, Dec 31)
        if count.get(hook, 0) >= limit or not os.environ.get(hook):
            deferred += 1
            continue  # stays unseen for a later run
        try:
            send(hook, staff_message(key, o) if unverified else message(key, o), key, o)
        except Exception as e:
            failed += 1
            print(hook, "post failed:", type(e).__name__)
            continue
        count[hook] = count.get(hook, 0) + 1
        seen[key].append(o["id"])
        save(seen)

    public = sum(n for hook, n in count.items() if hook != "WEBHOOK_STAFF")
    print(f"Run summary: {len(new)} new eligible offers; {public} public posts; "
          f"{count.get('WEBHOOK_STAFF', 0)} unverified casino alerts; {deferred} deferred; {failed} failed")
    print("Posts by channel: " + ", ".join(
        f"{hook}={count.get(hook, 0)}" for hook in
        ["HOOK_US", "HOOK_GLOBAL", "HOOK_GAMES", "HOOK_CASINO", "HOOK_SUBSCRIPTION", "HOOK_FINANCIAL", "WEBHOOK_STAFF"]))

if __name__ == "__main__":
    main()
