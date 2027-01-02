# Bread-winners-offer-bot

Scans GPT/reward sites and posts new offers to Discord.

## Sites

| Site | Domain | Offer source | Login |
| --- | --- | --- | --- |
| Sparkvey | sparkvey.com | public API | no |
| RewardFlow | rewardflow.me | public API | no |
| EarnQuid | earnquid.com | public API | no |
| CashInStyle | cashinstyle.com | public API | no |
| BitRewards | bitrewards.gg | public API | no |
| Cashinly | cashinly.org | public Supabase `offers` table | no |
| GemsLoot | gemsloot.com | public `/_api/offer/list` | no |
| EarnFlow | earnflow.gg | public Supabase `offers` table | no |
| EarnIt | earnit.gg | public `https://api.earnit.gg/v1/tasks` | no |
| EarnLynx | earnlynx.com | tRPC `task.list` and `wallOffer.list` | yes |
| Arc Rewards | arcrewards.net | `/account/offers` and `/account/arcscale-offers` | yes |
| CashTask | cashtask.net | logged-in `/dashboard/offers` | yes |

## Required GitHub Actions secrets

Public sites need no extra secrets.

Login sites are skipped cleanly when their secrets are missing. Add **one** option per site:

### EarnLynx
- `EARNLYNX_EMAIL` and `EARNLYNX_PASSWORD`
- or `EARNLYNX_SESSION_COOKIE`

### Arc Rewards
- `ARCREWARDS_SESSION_COOKIE` (full `Cookie` header from a logged-in browser). Password login is blocked by the site's captcha, so the session cookie is the reliable option.
- `ARCREWARDS_EMAIL` and `ARCREWARDS_PASSWORD` are accepted if the site later allows password login without a captcha.

### CashTask
- `CASHTASK_EMAIL` and `CASHTASK_PASSWORD` for an account that can open https://cashtask.net/auth/signin
- or `CASHTASK_SESSION_COOKIE` (full `Cookie` header, or the raw `__Secure-authjs.session-token` value)

```bash
pip install requests==2.32.3
python3 fetch_offers.py
python3 bot.py
```
