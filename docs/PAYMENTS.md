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
`invoice.paid`, `invoice.payment_failed`.

**Delete my data** cancels any subscription at once, before the account is deleted.

## Setting up Stripe (test mode first)

Do all of this with **Test mode** switched on in the Stripe dashboard.

1. **Product and prices:** Product catalog → Add product "InterVox Premium".
   Add three prices: $19.99 recurring monthly, $44.99 one-time, and $129.99
   recurring yearly. Copy each `price_...` id.
2. **Customer Portal:** Settings → Billing → Customer portal. Allow cancelling
   subscriptions (at period end), updating payment methods and viewing
   invoices. Save.
3. **Webhook:** Developers → Webhooks → Add endpoint
   `https://intervox.duckdns.org/api/billing/webhook` with the seven events
   above. Copy the signing secret (`whsec_...`).
4. **Promo code (optional):** Product catalog → Coupons → create one (for
   example 20% off once), then add a customer-facing promotion code to it.
   People type it on Stripe's Checkout page.
5. **Keys into the vault, never into chat or git.** The secret key is under
   Developers → API keys (`sk_test_...`):

   ```bash
   psql -d firecontrol -c "INSERT INTO ai_providers (slug, label, auth, is_active, app)
     VALUES ('stripe-test', 'Stripe (test mode)', jsonb_build_object(
       'secret_key', 'sk_test_...', 'webhook_secret', 'whsec_...',
       'price_monthly', 'price_...', 'price_3month', 'price_...', 'price_yearly', 'price_...'),
       true, 'intervox');"
   ```

   The price ids aren't secret, but keeping them in the same row makes the
   deploy step a single copy.

## Deploy and try it

The deploy goes through master (ticket `pending_review` → `pm approve T-n`).
Master pulls, rebuilds `api` and `purge` (the migrations are additive), and
copies the `stripe-test` values into `/srv/intervox/.env` as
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
new `stripe-live` vault row, and setting `PAYMENTS=on`. Only the owner
decides that.
