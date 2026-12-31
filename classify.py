"""Offer classification for the Bread Winners offer bot: casino check, game check, financial check.

The bot builds a list of known game titles from the current fetch (titles that any site labels as a game)
and passes it in, so a game listed without a category on one site is still recognised from another site.
"""
import re
import unicodedata

def categories(o):
    c = o.get("category")
    if isinstance(c, list):
        return [str(x).lower() for x in c]
    return [str(c).lower()] if c else []

def name_text(o):
    return str(o.get("name") or "").lower()

def desc_text(o):
    return str(o.get("description") or "").lower()

def full_text(o):
    return f"{' '.join(categories(o))} {desc_text(o)} {name_text(o)}"

_NOISE = re.compile(
    r"\b(?:ios|aos|android|iphone|ipad|desktop|web|mobile|mobileweb|us|usa|uk|ca|cpe|cpi|cpa|cpc|mr|multi|geo|incent|"
    r"rewarded|direct|new|users?|only|t1|t2|install|30|days)\b")

def title_key(name):
    """Normalised title used to match the same offer across sites (drops platform/geo/payout-model tags)."""
    v = unicodedata.normalize("NFKD", str(name or "")).casefold()
    v = "".join(ch for ch in v if not unicodedata.combining(ch))
    v = re.sub(r"[^a-z0-9]+", " ", v)
    v = _NOISE.sub(" ", v)
    return re.sub(r"\s+", " ", v).strip()

# ---------------------------------------------------------------- games
GAME_CATEGORY = {"game", "games"}
# Cashinstyle tags offers "cpe" (cost per engagement); on CashInStyle these are almost all mobile games.
CPE_NOT_GAME = re.compile(r"bigo|plant identifier|steps club|smartnews|smart news|nielsen|juiced", re.I)

# Reward / GPT / survey apps that sites sometimes label "game". They are not game offers.
REWARD_APPS = re.compile(
    r"freecash|free cash|bigcash|big cash|cashback club|steps club|justplay|just play|earnlab|earn lab|survey ?club|"
    r"testerup|tester up|\bcopper\b|cashcow|cash cow|prizebear|prize bear|playback rewards|prograd|reco social|reward rush|"
    r"rewardjoy|reward joy|klink|warmcash|warm cash|platacash|plata cash|mycashery|appkarma|benjamin|brandbee|scrambly|"
    r"swagbucks|karmawhale|karma whale|cashkarma|cash karma|pointpond|wisepal|lootup|xsolla|playtest|cashd\b|try ?rewards|"
    r"cashback|gift card|reward card|survey|timebucks|time bucks|featurepoints|inbox|\bero\b|wollo|super\.com|"
    r"game ?cash|primoplay|kachimp|richie games|snakzy|playout|rupiyo|minicash|earn money playing|\byotta\b|cash4quests|"
    r"moneyhi|madplay|cashgamer|cash giraffe|kashably|money earning app|mini ?cash|mistplay|swagbucks",
    re.I)

GAME_WORDS = re.compile(
    r"\bgames?\b|\bpuzzles?\b|\bmerge|match[\s-]*3|\bsort(?:ing)?\b|mahjong|sudoku|jigsaw|\bword(?:s|scapes)?\b|crossword|"
    r"\btycoon\b|\bidle\b|\brpg\b|tower defen[cs]e|kingdom|\bblast\b|\bjam\b|\bblocks?\b|\bbubbles?\b|"
    r"\btiles?\b|\bmonopoly\b|coin master|\bfarmville\b|\bcooking\b|\bchef\b|\bparking\b|\btraffic\b|\bshoot(?:er|ing)?\b|"
    r"\bheroes\b|\bdragon\b|\bsimulator\b|\badventure\b|\bescape\b|hidden objects?|dress ?up|\bfishing\b|\bchess\b|"
    r"\bdice\b|\byatzy\b|\byahtzee\b|\bfarkle\b|solitaire|\bcandy\b|\brunner\b|\bcraft\b|\bmining\b|\bbingo\b|travel town|"
    r"genshin|wuthering|roblox|forts\b|\bheist\b|\barrow|\bball\b|\bcube\b|\bjump\b|\bsaga\b|\bquest\b|\bmania\b|"
    r"checkers|draughts|doomsday|hole stars|prism drop|\bdrop\b",
    re.I)
GAME_PHRASES = re.compile(
    r"reach (?:level|board|stage|area|chapter)|complete (?:level|board|stage)|pass (?:level|stage)|"
    r"\bboard \d|complete \d+ levels|finish level|upgrade (?:your |the )?(?:meter|town|base|castle|slingshot)|"
    r"install and play|play the game|classic game of|play through the levels|free-to-play game|mobile game|puzzle game|merge game|casual game|arcade game|"
    r"\bgameplay\b|brain game|idle game|strategy game|card game|word game|match(?:ing)? game|simulation game",

    re.I)

def is_game_category(o):
    cats = set(categories(o))
    if cats & GAME_CATEGORY:
        return True
    if "cpe" in cats and not CPE_NOT_GAME.search(name_text(o)):
        return True
    return False

def build_known_games(offers_by_site):
    """Titles that at least one site labels as a game (excluding reward apps and casino-labelled offers)."""
    known = set()
    for offers in offers_by_site.values():
        for o in offers:
            if not is_game_category(o):
                continue
            if REWARD_APPS.search(name_text(o)) or CASINO_NAME.search(name_text(o)) or NOT_GAMES.search(name_text(o)):                continue
            if FIN_BRANDS.search(name_text(o)):                continue
            k = title_key(o.get("name"))
            if len(k) >= 4:
                known.add(k)
    return known

def looks_like_game(o, known_games=None):
    name = name_text(o)
    if REWARD_APPS.search(name) or NOT_GAMES.search(name):
        return False
    if FIN_BRANDS.search(name) and not re.search(r"solitaire stash", name):
        return False
    if is_game_category(o):
        return True
    if known_games and title_key(o.get("name")) in known_games:
        return True
    if GAME_WORDS.search(name):
        return True
    return bool(GAME_PHRASES.search(desc_text(o)))

NOT_GAMES = re.compile(
    r"bigo|hellofresh|hello fresh|disney\+|disney plus|hulu|identityiq|identity iq|courtyard|\btarget \$|amazon \$|best buy|"
    r"\bfubo\b|dazn|dimers|flowasis|\bbabki\b|pogo\b|tebrus|walmart|ebay|bath and body|shein|\bstash\b|yendo|"
    r"credit karma|transunion|upromise|grant cash|kalshi|uphold|crypto\.com|coinbase|perpay|monarch|netflix|spotify",
    re.I)

# ---------------------------------------------------------------- casinos
CASINO_CATEGORY = {"casino", "social_casino", "social casino"}
CASINO_NAME = re.compile(
    r"casino|slots?\b|sportsbook|(?<!no )(?<!no-)\bwager|case opening|sweeps coins|social sportsbook|"
    r"bluegem|cases\.gg|acebet|rustclash|clash\.gg|csgoroll|hellcase|stake\.us|roobet|rollbit|gamdom|chumba|pulsz|mcluck|"
    r"luckyland|crown coins|crowncoins|fortune coins|wow ?vegas|hello millions|sportzino|splashcoins|lucky ?bunny|zula casino|"
    r"stake\.?us|\bstake us\b|hard rock jackpot|highroller vegas|playfame|spinblitz|video poker|jackpot planet|coinsback casino|draftkings|myprize|\brolla\b|slotocash|\bpunt\b|hit fortune|"
    r"coastal vacation slots|grand fortune club|crown rips",
    re.I)
CASINO_STRONG = re.compile(
    CASINO_NAME.pattern + r"|social casino|sweepstakes casino|sweeps casino",
    re.I)
CASINO_WEAK = re.compile(
    r"sweeps(?!takes?)|\bbingo\b|\bpoker\b|\bbet\b|betting|pool\s*payday|blackout bingo|21\s*blitz|"
    r"cash[\s-]*games?|skill[\s-]*(?:based[\s-]*)?games?|win real (?:money|cash)|real money (?:games?|skill)|spin quest",
    re.I)
SWEEPSTAKES = re.compile(r"sweep-?stakes?", re.I)
SOLITAIRE = re.compile(r"solitaire|tripeaks|freecell|klondike|skip-bo|mahjong", re.I)
CASH_SOLITAIRE = re.compile(
    r"big card solitaire|solitaire cash|solitaire smash|solitaire clash|solitaire cube|cash.{0,20}solitaire|"
    r"solitaire.{0,40}(?:cash|real money|entry fee)|solitaire stash|entry fee|win real (?:money|cash)",
    re.I)

CASINO_TEXT = re.compile(r"casino(?![ -](?:themed|vibes|style))|slots?\b|sportsbook|sweepstakes coins|sweeps coins|(?<!no )\bwager", re.I)
GAMEISH_NAME = re.compile(r"pin spin|merge|sort|puzzle|time master|coin master|blast|jam\b", re.I)
PUZZLE_TEXT = re.compile(r"puzzle|sorting|match three|match 3|arcade|dice game|brain", re.I)

def is_casino(o, known_games=None, verified=False):
    """True for casino / betting / case-opening sites. Ordinary games (solitaire, dice, mahjong) are not casinos."""
    if verified:
        return True
    cats = set(categories(o))
    text = full_text(o)
    name = name_text(o)
    desc = desc_text(o)
    if REWARD_APPS.search(name) and not CASINO_NAME.search(name):
        return False
    if SWEEPSTAKES.search(name) and not re.search(r"casino|slots", text):
        return False
    if SOLITAIRE.search(name) and not CASH_SOLITAIRE.search(text) and not re.search(r"casino|slots?\b", name):
        return False
    if CASINO_NAME.search(name):
        if not (re.search(r"sort|puzzle|merge|match", name) and not re.search(r"casino slots|slots casino|vegas", name)
                and not re.search(r"deposit|wager|sweeps", desc)):
            return True
    if CASINO_NAME.search(desc):
        themed = bool(re.search(r"sort|puzzle|merge|match", name)) and not re.search(r"sportsbook|sweeps|deposit|(?<!no )wager|slots|casino(?![ -](?:themed|vibes|style))", desc)
        puzzle_name = bool(re.search(r"sort|puzzle|merge|match", name)) and not re.search(r"slots?\b|casino slots|slots casino|vegas", name)
        if not (looks_like_game(o, known_games) and ((themed and puzzle_name) or (not (cats & CASINO_CATEGORY)
                and not re.search(r"casino|sportsbook|sweeps|deposit|wager", desc)
                and not re.search(r"slots?\b|casino", name)))):
            return True
    if FIN_BRANDS.search(name) and not CASINO_TEXT.search(desc):
        return False  # some sites mislabel e.g. Acorns/Stash/SoFi as "casino"
    if cats & CASINO_CATEGORY:
        if "social_casino" not in cats and looks_like_game(o, known_games) and not CASINO_TEXT.search(desc) and not CASINO_NAME.search(name) \
                and not re.search(r"deposit|purchase|(?<!no )(?<!no-)wager", desc):
            return False  # ordinary games mislabelled "casino" by a site (Shelf Sort, Tap Jump, Treasure Push Party)
        return True
    if CASINO_STRONG.search(text):
        puzzle_theme = bool(re.search(r"sort|puzzle|merge|match", name)) and not re.search(r"deposit|sweeps|slots|casino(?![ -](?:themed|vibes|style))", desc)
        if not (looks_like_game(o, known_games) and not (cats & CASINO_CATEGORY)
                and (puzzle_theme or (not re.search(r"casino|sportsbook|sweeps|deposit|wager", desc)
                and not re.search(r"slots?\b|casino", name)))):
            return True
    if CASINO_WEAK.search(text):
        if looks_like_game(o, known_games) and not re.search(r"real (?:money|cash)|wager|entry fee|cash prize", text):
            return False
        if REWARD_APPS.search(name):
            return False
        return True
    if CASH_SOLITAIRE.search(text):
        return True
    return False

# ---------------------------------------------------------------- financial
FIN_CATEGORY = {"finance", "financial"}
FIN_BRANDS = re.compile(
    r"sofi|chime|yendo|futurecard|firstcard|ark7|\bstash\b|acorns|robinhood|webull|moomoo|public\.com|m1 finance|betterment|"
    r"kikoff|self financial|\bself: |credit karma|experian|\bdave\b|brigit|empower|albert|varo\b|\bcurrent\b|go2bank|onepay|one pay|"
    r"cash app|paypal|venmo|upgrade card|upgrade (?:inc|rewards)|mission lane|possible finance|grow credit|coinbase|kraken|"
    r"uphold|crypto\.com|gemini|wealthfront|fundrise|masterworks|bilt|aspiration|one finance|step mobile|step banking|"
    r"\bearnin\b|cleo|tilt|grant cash|credit genie|creditstrong|credit strong|klover|arro\b|debbie|kalshi|figure markets|"
    r"moneygram|western union|sezzle|perpay|dovly|kovo|lauren|greenlight|nibbles|cardright|rockwallet|etoro|refimenow|"
    r"national debt relief|nerdwallet|we report your rent|monarch|drop the deal|frontstory|transunion|myfico|super\.com cash",
    re.I)
FIN_WORDS = re.compile(
    r"\bbank(?:ing)?\b|invest|\bcredit\b|\bloans?\b|crypto|trading|\bbrokerage|savings|checking|cash advance|direct deposit|"
    r"\b(?:credit|debit|prepaid|secured|charge|banking|payment|virtual|visa|mastercard)[\s-]+cards?\b|money transfer|"
    r"prediction market|brokerage",
    re.I)

FIN_CATEGORY_NOT = re.compile(
    r"amazon business|chewy|doordash|courtyard|arbor|wisepal|franki|upromise|yotta|pogo|punt|novig|disney|hulu|mcafee|lyca",
    re.I)

def is_financial(o, known_games=None):
    name = name_text(o)
    if CASH_SOLITAIRE.search(full_text(o)) and SOLITAIRE.search(name):
        return False
    if FIN_BRANDS.search(name):
        return True
    if looks_like_game(o, known_games) or REWARD_APPS.search(name):
        return False
    cats = set(categories(o))
    if cats & FIN_CATEGORY and not FIN_CATEGORY_NOT.search(name):
        return True
    words = FIN_WORDS.search(f"{desc_text(o)} {name}")
    if words and words.group(0) in ("crypto", "credit", "savings", "banking", "bank", "invest") :
        # weak words: ignore when they only describe payouts ("cash out to crypto") or card payments
        ctx = f"{desc_text(o)} {name}"
        strong = re.search(r"\bbank(?:ing)? account|open (?:a|your) .{0,20}account|invest|brokerage|crypto exchange|buy (?:and sell )?crypto|"
                           r"credit score|build (?:your )?credit|credit card approval|savings account|checking", ctx)
        if not strong and words.group(0) in ("crypto", "credit", "savings", "banking"):
            return False
    return bool(words)
