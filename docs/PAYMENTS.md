# Payments: Premium with Stripe (T-204)

InterVox has free allowances per feature, and **Premium** removes them. Card
details are entered only on Stripe's own pages (Checkout and the Customer
Portal); InterVox never sees or stores them. The server keeps the Stripe
customer and subscription ids, the plan, and when Premium ends.

## Plans

| Plan | Price | Stripe price | Setting |
|---|---|---|---|
| Premium Monthly | $19.99 / month | recurring, monthly | `STRIPE_PRICE_MONTHLY` |
| 3-Month Pass | $44.99 once | one-time; lasts `PASS_DAYS` (90) | `STRIPE_PRICE_3MONTH` |
| Premium Yearly | $129.99 / year | recurring, yearly | `STRIPE_PRICE_YEARLY` |

Prices live in Stripe, so a price change only needs a new price id. A second
pass bought before the first ends adds 90 days. Three days before a pass ends,
the dashboard shows a reminder to buy another or choose a plan.

**Switching between plans (T-209).** A subscription and a pass have separate
end dates (`billing_accounts.premium_until` for the subscription and
`pass_until` for the pass), so neither can cut the other short. Premium runs
while either one does.

| You have | Monthly / Yearly | 3-Month Pass |
|---|---|---|
| nothing | Checkout | Checkout, starts now |
| a pass | Checkout; billing starts when the pass ends (`trial_end`) | adds 90 days |
| Monthly or Yearly, renewing | switch in Manage billing (Customer Portal) | cancel first; the pricing page says so (409 otherwise) |
| Monthly or Yearly, cancelled | renew or switch in Manage billing | Checkout; the pass starts the day the plan ends |

The old subscription's later events (`updated`, `deleted`) only change the
subscription fields, never `pass_until`. If someone renews a cancelled plan
*after* buying a pass, both run at once: the pass days don't move. That's
rare, and they chose both.

## Free allowances

All of them are in one table, `FREE` in `backend/app/services/billing.py`. They
are lifetime uses per account, and usage from before T-204 shipped doesn't
count: every existing account starts with its full allowance.

| Feature | Free | Feature | Free |
|---|---|---|---|
| Interview (up to 30 min) | 1 | Try again | 3 |
| Reverse / pressure / panel / negotiation (15 min) | 1 each | JD decoder | 3 |
| Debrief | 1 | Coding round, system design round | 1 each |
| Gap analysis, cheat sheet, thank-you email | 1 each | Company research, questions-to-ask coach | 1 each |
| Chat Lab | Premium only | | |

- A use is reserved with one conditional UPDATE **before** any Fire call (two
  tabs can't both take the last use). If the call then fails, the use is given back.
- Once the uses run out, the API answers **402** `{"code": "payment_required"}`.
  The website then opens the upgrade dialog, which says so politely and offers "See plans".
- Admins (`ADMIN_EMAILS`) and demo accounts are exempt and never see billing.
- The monthly Fire budget (`FIRE_MONTHLY_BUDGET_USD`) limits free users only.
  Premium spend is tracked separately and appears on `/admin`. The daily caps
  (minutes, decoder runs, voice replies, Chat Lab calls) still apply to
  everyone, Premium included.
- The Android app shows no checkout buttons, only "Premium is available on the
  website". The APK comes from GitHub Releases, not the Play Store.

## The switch: `PAYMENTS`

| Value | Who sees the paywall and pricing |
|---|---|
| `off` (default) | nobody: the app behaves exactly as before T-204 |
| `test` | only the accounts in `PAYMENTS_TEST_EMAILS`; needs an `sk_test_` key |
| `on` | every signed-in account except admins and demo accounts |

With `APP_ENV=production`, the app refuses to start when `PAYMENTS` is `test`
or `on` and any Stripe setting is missing. It also refuses `test` with a
live (`sk_live_`) key.

## API (`/api/billing`)

| Route | What it does |
|---|---|
| `GET /plans` | the three plans and their prices |
| `GET /me` | plan, end/renewal date, uses left per feature (404 when payments don't apply) |
| `POST /checkout` `{plan}` | a Stripe Checkout URL (`monthly`, `pass`, `yearly`); promo codes allowed |
| `POST /portal` | a Customer Portal URL (cancel, change card, invoices) |
| `POST /sync` | reads the latest state from Stripe (the success page calls it) |
| `POST /webhook` | Stripe events; signature checked, each event handled once |

Checkout returns to `<website>/billing/success`, and the Portal returns to
`<website>/account`. The website is the request's `Origin` if it's in
`CORS_ORIGINS`, otherwise the first `CORS_ORIGINS` entry.

Webhook events used: `checkout.session.completed`,
`checkout.session.async_payment_succeeded`, `customer.subscription.created`,
`customer.subscription.updated`, `customer.subscription.deleted`,
`invoice.paid`, `invoice.payment_failed`, `charge.refunded`.

**Refunds (T-213).** A 3-Month Pass is final once paid: the website has no
cancel or refund button. People stop automatic payments by cancelling Monthly
or Yearly in Manage billing. If the owner refunds a pass by hand in the Stripe
dashboard, a **full** refund takes back that pass's 90 days (Premium ends if no
days are left); a partial refund changes nothing. To refund a subscription,
also cancel it in Stripe: its own events then end that Premium.

**Delete my data** cancels any subscription at once, before the account is deleted.

## Local currencies (Adaptive Pricing)

Every Checkout session turns on Stripe **Adaptive Pricing**
(`adaptive_pricing: {enabled: true}` in `stripe_billing.checkout`). People
outside the US see the price in their own currency on Stripe's page and pay in
it, at a rate Stripe guarantees for 24 hours. The customer pays the 2–4%
conversion fee; InterVox pays nothing extra. Renewals keep charging the
subscriber's local currency.

USD stays the base. The prices, the Checkout session's `currency` and
`amount_total`, and the pricing page all stay in US dollars. The local amount
is only in Stripe's `presentment_details`. Premium never looks at amounts or
currencies: a subscription follows its price id (or `metadata.plan`) and
status, and a pass follows `payment_status`
(`test_paying_in_another_currency_gives_the_same_premium`,
`test_a_pass_paid_in_yen_lasts_90_days`). Refunds go out in USD at the
original rate.

Checkout is limited to cards with `allowed_payment_method_types`. The account's
API version (2026-11-18) refuses the older `payment_method_types` (T-206).
For cross-border subscriptions, Adaptive Pricing works with cards, Link, Apple
Pay and Google Pay.

To see it in test mode, give a Checkout email such as
`test+location_FR@example.com`.

## Stripe setup (test mode: done 2026-12-14)

These were created through the API in the test-mode sandbox ("Intervox
sandbox", US, USD):

- Product **InterVox Premium**, with three prices: $19.99 recurring monthly
  (lookup key `premium_monthly`), $44.99 one-time (`premium_3month`), and
  $129.99 recurring yearly (`premium_yearly`).
- The **Customer Portal** configuration (the default one): cancel at period
  end, update payment method, invoice history, update email and address, and
  switch between Monthly and Yearly (prorated and invoiced at once; the
  quantity can't be changed, T-209).
  Default return URL `https://www.intervox.site/account`.
- A **webhook** to `https://intervox.duckdns.org/api/billing/webhook` for
  the eight events above (`charge.refunded` added 2026-12-14, T-213).
- Coupon "Launch 20% off" (20% off, once) with the promotion code
  **`LAUNCH20`**. People type it on Stripe's Checkout page.

Everything lives in the vault row **`stripe`**, never in chat or git:

| `auth` key | Goes into `.env` as |
|---|---|
| `secret_key` (`sk_test_...`) | `STRIPE_SECRET_KEY` |
| `webhook_secret` (`whsec_...`) | `STRIPE_WEBHOOK_SECRET` |
| `price_monthly` | `STRIPE_PRICE_MONTHLY` |
| `price_3month` | `STRIPE_PRICE_3MONTH` |
| `price_yearly` | `STRIPE_PRICE_YEARLY` |
| `product`, `portal_configuration`, `webhook_endpoint` | not used by the app (for reference) |

```bash
psql -d firecontrol -Atc "SELECT jsonb_object_keys(auth) FROM ai_providers WHERE slug = 'stripe';"
```

## Support

Customers write to **[support@intervox.site](mailto:support@intervox.site)**
(`hello@intervox.site` forwards to the same inbox). The website shows it in the
footer of every page, on Account, Pricing and the payment success page, in the
upgrade dialog, and in messages about failures. To change it, edit
`SUPPORT_EMAIL` in `frontend/src/lib/support.js` (and this page, the README and
the project report).

## Deploy and try it

The deploy goes through master (ticket `pending_review` → `pm approve T-n`).
Master pulls, rebuilds `api` and `purge` (the migrations are additive), and
copies the `stripe` vault values into `/srv/intervox/.env` as
`STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and `STRIPE_PRICE_*`. It keeps
**`PAYMENTS=off`**, so nothing changes for anyone.

To try it, set `PAYMENTS=test` and add one ordinary (non-admin) account to
`PAYMENTS_TEST_EMAILS`, then restart `api`. Signed in as that account:

- Buy each plan with card `4242 4242 4242 4242` (any future date, any CVC), once
  with the promo code.
- Cancel the subscription in Manage billing. Premium stays on until the period
  ends, then the account returns to its free allowances.
- Use card `4000 0000 0000 0341` to test a failed payment. Premium stops as
  soon as the subscription is `past_due`, and the Account page asks for a new
  card. Premium comes back once the card is updated and the invoice is paid.
- Check that `/admin` shows the Premium spend separately.

Going live later means repeating these steps in live mode with live keys, in a
new `stripe-live` vault row (the test-mode row is `stripe`), and setting `PAYMENTS=on`. Only the owner
decides that.
