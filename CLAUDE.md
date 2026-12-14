# AI Mock Interviewer

A mock interviewer for any job. Users upload a résumé and job description, pick a duration (10 / 30 / 45 / 60 min or custom 5–60), answer out loud, and get a scored report with "stronger version" rewrites of their answers. In the first release the interviewer replies in text; later it speaks.

Full spec: `docs/SPEC.md` (read the relevant section before starting each phase). This file is the working summary for Claude Code.

## Hard rules

1. **Minimal cost.** Free tiers and open source everywhere, except Fire API usage (transcribe, chat, speech) and Stripe (Premium payments, T-204: users pay; we only pay Stripe's per-payment fee). Never add another paid service or dependency.
2. **The Fire key never leaves the backend.** It lives only in `backend/.env` as `FIRE_API_KEY`. `.env` is in `.gitignore` from the first commit. The browser never calls Fire; every Fire call goes through Flask. Never print, log, or hard-code the key.
3. **Never store audio or video.** Each answer clip is sent to Fire for transcription and then discarded; only text is saved. Debrief is recall-only: never accept uploads of real interview recordings.
4. **Never invent experience** in "stronger version" rewrites. Use only facts from the user's résumé or answers; use placeholders like `[add the result you achieved]` for missing details.
5. **Respectful at every pressure level.** No insults, slurs, or personal attacks in pressure mode or role-plays.
6. **Scores are practice feedback**, not assessments. Show a disclaimer for licensed/specialized professions.

## Interviewer rules (check after every phase)

`docs/INTERVIEWER_RULES.md` defines how the interviewer and coach must behave (core behavior, preparation, interview controls, adaptive difficulty, scoring, coaching, personalities, modes, report, story bank, safety). **At the end of every phase, check everything built so far against it**, add a dated section to `docs/RULES_CHECK.md` (✅ / ⚠️ / ❌ / ⏳ per area, with evidence), and file a ticket for every gap before calling the phase done.

## Stack

| Layer | Choice |
|---|---|
| Frontend | React + Vite + Tailwind; MediaRecorder API records each answer (webm/opus) |
| In-browser | Monaco (code), Excalidraw (whiteboard), MediaPipe (body language, opt-in) |
| Backend | Flask (Python), JWT auth; the only component that talks to Fire |
| Speech-to-text | Fire `POST /v1/transcribe` (Whisper Large v3 Turbo) |
| Interviewer brain | Fire `POST /v1/chat` |
| Interviewer voice | Browser Web Speech API (free, default); Fire `POST /v1/speech` (`FIRE_SPEECH_MODEL`, default `tts-kokoro`, ~$0.0003 per short reply) behind `VOICE_PROVIDER=fire` |
| Database | MySQL 8 |
| Hosting | Oracle Cloud Always Free VM (Docker Compose + Caddy); frontend on Vercel |
| Optional later | LiveKit Agents (real-time voice, peer practice); Hume EVI (emotion experiment) |

No LiveKit, local Whisper, or local TTS is needed for phases 1–10.

## Fire API

- Capabilities list: https://fire.prosaga.net/v1/capabilities (check it for exact request/response shapes before writing a client).
- `POST /v1/transcribe`: JSON `{"audio": "data:audio/webm;base64,..."}` or an https URL; up to ~25 MB per clip; returns `{"text": ...}`. No timestamps.
- `POST /v1/chat`: all interviewer turns, plans, rubrics, scoring, rewrites.
- `POST /v1/speech`: interviewer audio (voice stage 3 onward).
- All calls live in `backend/app/services/fire.py` (one client: transcribe, chat, speech). Timeouts, one retry on 5xx, clear error messages to the frontend.
- Cap answers at 5 minutes (well under the 25 MB clip limit).
- Chat model is `FIRE_CHAT_MODEL` (default `gpt-4o-mini`; Fire's own default, Claude Sonnet, is far pricier).
- Track Fire spend per user in `usage_limits` from each response's `meta.price.usd`. **Total Fire budget: $1/month** (`FIRE_MONTHLY_BUDGET_USD=1`); new sessions pause when it's reached.

## Voice stages

| Stage | User | Interviewer | Fire calls per turn |
|---|---|---|---|
| 1. Text (dev only) | types | text | chat |
| 2. Speak in, text out (first release) | speaks | text | transcribe + chat |
| 3. Turn-based voice | speaks | speaks | transcribe + chat + speech |
| 4. Real-time (optional) | speaks | speaks, can interrupt | LiveKit agent |

Turn-based limits to design around: 1–3 s pause per turn (show a thinking indicator; later a pre-recorded "Mm-hm"); no mid-answer interruptions (nudges and pressure happen between answers); no timestamps (measure answer duration in the browser; pace = words ÷ duration); Whisper keeps "um"/"uh" (verified live 2026-10-09 with a synthesized clip), so filler counts are usable.

## Repo layout

```
/frontend          React app (Vite)
  /src/pages       Setup, Interview, Report, Dashboard, StoryBank, Decoder, Debrief
  /src/components  Recorder (record button + silence auto-stop), Timer, Transcript, ...
  /src/lib         api client
/backend           Flask API
  /app/routes      auth, documents, sessions, turns, reports, stories, debriefs, decoder
  /app/services    fire.py, parsing.py, planning.py, interviewer.py, timer.py, scoring.py, analytics.py, reports.py, stories.py, limits.py
  /app/prompts     one file per prompt (plan, rubric, interviewer_turn, score (incl. rewrite), report_summary, story_extract, decoder, ...)
  /app/modules     behavioral, resume_deepdive, technical, coding, system_design, case, roleplay, scenario, portfolio
  /app/modes       standard, reverse, pressure, panel, negotiation
  /app/models      SQLAlchemy models
  /migrations
  .env             FIRE_API_KEY, DB creds (never committed)
  .env.example     same keys, empty values
/evals             AI-candidate harness (strong / weak / rambling, across job fields): run.py, harness.py, fields.py
docker-compose.yml
Caddyfile
.gitignore         must include .env
```

## Core concepts

- **JD analysis** → field, seniority, competencies, which format modules fit.
- **Question plan** → sections with minute budgets that sum to the chosen duration, plus a reserve list of bonus questions. Editable by the user before starting.
- **Rubric** → per-session, built from JD competencies + universal criteria (structure, clarity, relevance).
- **Format modules** → reusable interviewer behaviors; any job = a mix of modules. New field = new mix, not new code.
- **A turn** = browser uploads clip + duration → Flask: Fire transcribe → save text → Fire chat (with timer state) → return next interviewer message (text, and audio from stage 3).
- **Timer lives in the backend**, not the LLM. Each chat call includes elapsed/remaining time per section so the interviewer moves on or wraps up between answers.
- **Reports generate after the session**, question by question in a background thread (`REPORTS_INLINE` runs them in-request for tests). One Fire chat call per question scores it and writes the stronger version; one more writes the verdict reasoning and top 3 takeaways. Weighted scores, verdict thresholds and delivery analytics (pace, fillers, time vs budget) are computed in Python. A failed run keeps finished questions; re-requesting only pays for the rest. "Try again" saves `attempt_no` > 1 and scores that answer alone (daily cap `DAILY_RETRIES`).

## Modes

standard · reverse (AI is the candidate) · pressure (levels 1–5, between-answer pressure, composure score) · debrief (recall-only, text saved, no audio) · panel (2–3 voices, stage 3+) · negotiation (recruiter role-play) · peer (needs optional real-time stage)

## Database tables

users · documents · jd_analyses · sessions · questions · answers (attempt_no for retries, started_ms/ended_ms/duration_ms) · evaluations · reports · stories · debriefs · peer_rooms · question_bank (spaced repetition) · usage_limits (incl. decoder_runs, fire_spend_usd)

Flexible LLM output is stored in JSON columns. No table stores audio/video. Documents auto-delete after 30 days unless saved.

## Usage and cost guards

- Per-user daily caps in `usage_limits` (start: 60 interview minutes, one 60-min session, 5 decoder runs) plus a $1/month total Fire spend ceiling.
- Default durations shown first: 10 and 30 minutes.
- Text-reply mode (stage 2) stays available as the cheaper option after spoken replies ship.

## Conventions

- Python: type hints, black formatting, one service function per responsibility.
- All prompts live in `/backend/app/prompts` as plain text templates, never inline.
- LLM responses that feed the app must be JSON validated with Pydantic; retry once on invalid JSON.
- Secrets only in `.env` (never committed); provide `.env.example`.
- Every feature gets at least one test; Fire calls are mocked in tests.
- Commit after each working feature.

## Build phases

1. Foundation (repo, `.env` + `.gitignore`, auth, schema, React shell)
2. Text-only brain — voice stage 1 (upload → JD analysis → plan → rubric via Fire chat; typed answers)
3. Speak in, text out — voice stage 2, first release (recorder, silence auto-stop, Fire transcribe → chat, timer, all durations)
4. Report and recommendations (scores, rewrites, delivery analytics, Try again)
5. Any-job support (modules, role-play, per-role rubrics)
6. Turn-based voice — voice stage 3 (Fire speech, persona voices, latency tricks)
7. Progress and story bank
8. Signature modes (decoder, debrief, reverse, pressure)
9. Extras (coding, whiteboard, panel, body language, gap analysis, company research, negotiation, cheat sheet, thank-you email)
10. Deploy and harden (Oracle VM, Vercel, caps, eval harness, privacy controls)
11. Optional: real-time voice with LiveKit (interruptions, peer practice)
12. Optional: Hume EVI experiment

**Payments (T-204, built 2026-12-09/11, API deployed DARK 2026-12-14 at `a4f8fa4` with `PAYMENTS=off`):** Premium via Stripe Checkout + Customer Portal, test mode only (Monthly $19.99, 3-Month Pass $44.99 one-time for `PASS_DAYS`=90 and stacking, Yearly $129.99; price ids from `STRIPE_PRICE_MONTHLY/3MONTH/YEARLY`; promo codes on Stripe's page). Lifetime free allowances per feature in one table, `billing.FREE` (`services/billing.py`), reserved with one conditional UPDATE before any Fire call and given back on failure; usage before T-204 doesn't count. Used up means 402 `{"code":"payment_required"}`, and the website's `components/UpgradeDialog.jsx` opens from `lib/api.js`. Chips in `components/FreeUses.jsx`; `/pricing`, `/billing/success`, Account Manage billing, and the pass-ending banner in `components/BillingCards.jsx`. `PAYMENTS=off|test|on` (default off; test = `PAYMENTS_TEST_EMAILS` only and needs `sk_test_`); admins and demo accounts are exempt; nothing billing-related shows unless `/auth/me` returns `billing`. The $1 Fire budget limits free users only (Premium spend shown apart on `/admin`). Stripe code in `services/stripe_billing.py`, `routes/billing.py` (`/api/billing`: plans, me, checkout, portal, sync, webhook with signature check and idempotency). Delete my data cancels the subscription first. Subscription and pass keep separate end dates (`premium_until` vs `pass_until`, T-209): a pass bought while a cancelled plan still runs starts when it ends; a renewing plan must be cancelled first; Monthly↔Yearly switching is in the Customer Portal. A pass is final once paid (owner policy, no cancel/refund button); a full refund issued in the Stripe dashboard takes back that pass's 90 days (`charge.refunded`, T-213). Backups carry date and time in the name (T-211). The Android app has no checkout buttons. Setup, vault row `stripe` and test cards: `docs/PAYMENTS.md`. Stripe test-mode objects created 2026-12-14 (product, 3 prices, default portal config, webhook, `LAUNCH20`), all ids + webhook secret in vault row `stripe`. Checkout uses Adaptive Pricing (local currency abroad, USD base; Premium never reads amounts/currencies) and `allowed_payment_method_types` (the old `payment_method_types` is refused by API 2026-11-18, T-206). Live `.env` has the 5 `STRIPE_*` keys, `PASS_DAYS=90`, `PAYMENTS=off`. Next: a `PAYMENTS=test` card run with one test account (its own ticket; turning payments on is an `.env` change through master).

**Current phase:** 10 done and LIVE (2026-10-11) as **InterVox**: frontend https://www.intervox.site (custom domain, Namecheap DNS; apex redirects to www) and https://intervox-pi.vercel.app (both Vercel, auto-deploy main; live `CORS_ORIGINS` lists all three, T-138), API https://intervox.duckdns.org on the devbox (Oracle refused the sign-up): `/srv/intervox`, `docker compose -f docker-compose.yml -f deploy/compose.devbox.yml`, nginx site `intervox` + certbot, root cron backup at 03:00 (`deploy/backup.sh`, `/root/backups`). Server deploys go through master: ticket `pending_review` with a deploy plan → user runs `pm approve T-n` → master pulls and rebuilds (website-only changes need no server deploy). Live budget: `FIRE_MONTHLY_BUDGET_USD=1` (it was 1.45 for October 2026 only; reset 2026-11-18, T-145). Privacy: daily purge of expired documents (`flask purge-expired`), Delete my data (`DELETE /api/auth/me`, spend kept in `anon_spend`), revocable read-only report links (`/shared/:token`), all in `services/privacy.py`. Admin usage page (`/admin`, `ADMIN_EMAILS`, `services/admin.py`). Hardening: login/signup/delete rate limits (`services/ratelimit.py`), `APP_ENV=production` refuses unsafe settings, `TRUST_PROXY` behind Caddy, gunicorn. Deploy: `docker-compose.yml` (MySQL 8.4, api, purge, Caddy) + `Caddyfile` + `deploy/env.example` + `deploy/backup.sh`; `frontend/vercel.json`. Eval harness: `evals/run.py --mock|--live` (AI candidates through the real API, simulated clock, budget guard, persona-drift checks; results in `evals/results/`, gitignored); a live run costs ~$0.02 per candidate. SQLite tests enforce foreign keys like MySQL. Scoring weights are fixed in code: role 70%, communication 30% (`planning.share_weights`). API and website live at `d0cf7da` (2026-12-09, T-202: the demo coach gets no invite link (403 with an explanation; nobody can join the fictional demo org, and while `ORG_FEATURE=admin_only` every non-admin recipient got a 404); the Join page names every reason instead of "expired"). Before that `3bbf82e` (2026-12-07, T-179 guest browsing: signed-out visitors open New interview, Debrief, Reverse, Chat Lab, Story bank and the JD decoder and fill in forms as browser drafts; `components/SignInDialog.jsx` opens on Start/submit and the action carries on after sign-in; nothing reaches Fire before sign-in; JD decoder gives one free decode per visitor ever (`ANON_DECODER_RUNS=1`, all-time, then 429), verified live 2026-12-07). Before that `c0b96ee` (agency demo, below), and before that `aba1cc3` (2026-11-25, T-162/T-163/T-164 rewrite fixes: `fill_result` loose match, `drop_soft_hedges`, `drop_told_result_placeholder`; eval 2026-11-25: strong 3.98 / rambling 3.56 / weak 2.37, T-161 kept as designed). Before that `43c7ea7` (2026-11-23, T-154/T-155/T-156 deployed: daily Fire-voice cap `DAILY_VOICE_REPLIES`, root-only backups, Google sign-in on web + Android via `POST /api/auth/google`, `GOOGLE_CLIENT_IDS`, steps in `docs/GOOGLE_SIGN_IN.md`); no open tickets (T-149/T-150/T-151 closed 2026-11-24 after a phone test: APK interview, Google sign-in, PWA install from the website). Phases 1–9 done earlier (see docs/RULES_CHECK.md). Since launch: Run button (Python via Pyodide, JavaScript; in-browser Web Worker), 1–10 chosen coding/design questions (4/5-min floors; plan-decided rounds need 8/10 min), light-default theme with a dark switch, recorder fixes (latest-callback ref, 8 s early pause, stable Cancel). 2026-10-12/13 (T-89–T-135): many scorer/rewrite guards decided in code (gap check per point, off-subject match in `scoring.cap_off_subject`, `fill_result`, `restore_context`, `drop_named_subject`), pressure time-up cut-in (`answers.cut_off`), deleted-account tokens refused (JWT user lookup), panel + pressure together (`pressure.is_on`), no pressure on coding/system design questions (`pressure.exempt`), reverse-mode candidate voice (browser), panel handover without "Thanks." under pressure. T-136/T-137: delete an interview from the dashboard (`DELETE /api/sessions/<id>`; spend, caps and stories kept); every confirmation uses `components/ConfirmDialog.jsx` (`useDialogs().confirm/notify`, never `window.confirm`/`alert`); Your interviews collapses to 3 + Show all (N), remembered in localStorage. T-141/T-142: after an off-topic answer the interviewer leaves the question neutrally ("Let's leave <topic> there."); a general question (not a résumé item) answered about something else is caught by a narrow `subject_check` call (`scoring.off_general_subject`, only on a clear "no"; Relevance capped at 2, skeleton rewrite). **Chat Lab** (`/lab`, T-146, `services/lab.py`, `routes/lab.py`, `prompts/lab_*.txt`): prep chat (résumé + JD), debate (for/against at temp 1, judge at temp 0, score /5), compare (two model/temperature settings), per-agent settings saved in the browser; models GPT-4o mini and Claude Haiku 4.5 only, temperature ≤ 1 (Fire's max); `lab_guard.txt` always appended after user-edited prompts; `LAB_DAILY_CALLS=10` per user per day (chat 1, compare 2, debate 3) reserved in one conditional UPDATE on `usage_limits.lab_calls` before any Fire call, failed calls given back; nothing stored. **Android app** (T-147): Capacitor 8 in `frontend/android` (`npm run build:android`), WebView origin `https://app.intervox.site` (needs to be in live `CORS_ORIGINS`), signed release APK built by GitHub Actions (`.github/workflows/android.yml`, T-157: on demand + pushes touching `frontend/**`, keystore from secrets `KEYSTORE_BASE64`/`KEYSTORE_PASSWORD`/`KEY_ALIAS`/`KEY_PASSWORD`, fails unless signer SHA-1 is 84:EA:…:00:2B, versionCode = 100 + run number (T-159), APK as a run artifact and, from the `release` job, a GitHub Release `v1.1.<run>` with `InterVox.apk` linked from the README via releases/latest, T-160); Mac fallback with `~/.intervox/keystore.properties` (never in the repo); steps in `docs/ANDROID.md`. The WebView has no speech of its own, so the app gets Fire audio for interviewer replies (`VOICE_FIRE_FALLBACK=1`, T-148; `voice.usesFireVoice`). Installable PWA (`public/manifest.webmanifest`, `public/sw.js`, `lib/pwa.js`, T-149); phones get a Menu nav and no coding/whiteboard rounds (`lib/useSmallScreen.js`, T-150); icons from `frontend/scripts/icons.sh` (T-151). Recruiter-facing `README.md` (T-160: screenshots in `docs/images/`, architecture, eval results from `evals/results/eval-20261125-024923.json`). Project report: `docs/project-report.md` + `docs/InterVox-Project-Report.pdf` (keep current when features change). Website-only changes go live via Vercel with no server deploy. **Agency demo** (T-166, API and website live at `c0b96ee` since 2026-11-25; migration `57a06fd91019`; nightly `demo-reset` cron at 04:30 installed): organizations with admin/coach/candidate roles (`models/org.py`: `organizations`, `org_members.consent_at`, `org_invites`, `assignments`, `report_comments`; `users.is_demo`; additive migration `57a06fd91019`), `services/orgs.py` + `routes/orgs.py` (`/api/orgs`: invites, consent, coach dashboard with latest/trend/weak areas/needs practice, candidate detail and read-only reports, assignments, comments, branding), website `/coach`, `/coach/:org/candidates/:id[/report/:sid]`, `/org/:id/settings`, `/join/:token`, plus an Assignments card, coach comments on Report and a sharing switch on Account. Access in `services/access.py`: `ORG_FEATURE=off|admin_only|on` (default `admin_only`); `@org_route`/`@demo_route` return a plain 404 to anyone not allowed (table test over every route in `tests/test_orgs_access.py`); `/auth/me` adds `orgs`/`can_use_demo`/`is_demo` only for allowed accounts. Demo: fictional "Northstar Career Partners" (`app/demo_data.py`, `services/demo.py`; coach Morgan Ellis, 6 candidates, demo-ready Alex Chen (strong) and Jordan Reyes (struggling)), `flask demo-reset` (no Fire calls; nightly root cron 04:30 per `docs/DEPLOY.md`); demo accounts (`@demo.intervox.invalid`, no password) open only via `POST /api/demo/view-as` from `/admin` or `/demo` (2-hour token with `viewer_admin`, re-checked against `ADMIN_EMAILS` in the JWT user lookup); `fire.get_fire()` refuses demo accounts (403), as do login, Google, Delete my data and share links. T-167 closed as deferred: before `ORG_FEATURE=on`, add leaving an org, revoking invite links, and editing/deleting comments.

## Running locally

```bash
# Backend (python3-venv isn't installed on devbox, so bootstrap pip into the venv)
cd backend
python3 -m venv --without-pip .venv && python3 -m pip --python .venv/bin/python install pip
.venv/bin/python -m pip install -r requirements-dev.txt
cp .env.example .env            # fill in DATABASE_URL, SECRET_KEY, JWT_SECRET_KEY
# On devbox: MySQL 8 is installed; DB creds are in the vault (ai_providers slug
# mock-interviewer-db) and the Fire key under slug fireapi. backend/.env is already filled.
FLASK_APP=wsgi.py .venv/bin/flask db upgrade
FLASK_APP=wsgi.py .venv/bin/flask run -p 5000
.venv/bin/python -m pytest      # tests use in-memory SQLite; Fire is always mocked
.venv/bin/black app tests

# Frontend (Vite proxies /api to Flask on :5000)
cd frontend && npm install && npm run dev
npm test && npm run lint
```

Schema changes: edit `app/models`, then `flask db migrate -m "..."` and review the generated file.
