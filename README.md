# Bread-winners-offer-bot

Scans GPT/reward sites and posts new offers to Discord.

## Sites

Sparkvey, RewardFlow, EarnQuid, CashInStyle, BitRewards, and EarnLynx.

Most sites are read from a public, logged-out offer list. EarnLynx keeps its catalog behind login (`https://earnlynx.com/dashboard/tasks`, tRPC `task.list` and `wallOffer.list`).

## EarnLynx credentials

Add **one** of these to GitHub Actions secrets (and to the environment for local runs):

1. `EARNLYNX_EMAIL` and `EARNLYNX_PASSWORD` for an EarnLynx account that can open `/dashboard/tasks`
2. `EARNLYNX_SESSION_COOKIE` — either the raw `better-auth.session_token` value, or a full `Cookie` header copied from a logged-in browser session

Until those secrets exist, EarnLynx fetches fail and the other sites keep running.

```bash
pip install requests==2.32.3
EARNLYNX_EMAIL=... EARNLYNX_PASSWORD=... python3 fetch_offers.py
python3 bot.py
```
