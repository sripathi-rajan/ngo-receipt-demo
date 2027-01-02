# NGO Donation Receipt, Email & Tracking Automation

End-to-end pipeline: Razorpay/Stripe webhooks → pillar routing → personalized
thank-you email + PDF receipt (via Google Apps Script) → Gmail labels, Drive
archive, and a live Google Sheet tracker.

## Architecture

```
Razorpay / Stripe  ──webhook──▶  Flask app (app.py, Docker/Gunicorn)
                                     │  verifies signature, dedupes via SQLite,
                                     │  routes by pillar code from CSV,
                                     │  generates PDF receipt
                                     ▼
                          Google Apps Script Web App (google_apps_script_Code.gs)
                                     │  sends email via Gmail
                                     │  labels: Donations/<Pillar>
                                     │  saves PDF: NGO Receipts/<Pillar>/
                                     │  appends row to "Donations" tab,
                                     │  rebuilds "Summary" tab
                                     ▼
                          Google Sheet "NGO Donation Tracker"
```

## Pillar routing

`NGO_Campaign_Rules.csv` is the single source of truth for pillar codes →
pillar names → email templates. To add a pillar or sub-campaign, edit only the
CSV — no code changes.

Supported code formats (matched deterministically, most specific first):

- Exact: `GS-25`, `GS`
- Bracketed in description: `[GS] Gnanam Series donation`
- Fallback: **General Corpus (GC)** if no valid code is found

To tag a campaign, put the code in the Razorpay/Stripe payment `notes` /
`metadata` field `pillar_code` (or `campaign_code`), or prefix the campaign
title/description.

## Local development

```bash
pip install -r requirements.txt
python app.py          # serves on :8080
```

Test endpoints:

```bash
curl http://localhost:8080/health
```

## Docker / Render deployment

```bash
docker build -t ngo-receipt .
docker run -p 8080:8080 --env-file .env ngo-receipt
```

On Render: create a Web Service from this repo; Render auto-detects the
`Dockerfile`. Set all env vars below in the dashboard.

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `GAS_MAIL_URL` | Yes (prod) | Deployed Apps Script web app URL (`.../exec`) |
| `GAS_MAIL_SECRET` | Yes (prod) | Shared secret checked by `doPost` |
| `RAZORPAY_WEBHOOK_SECRET` | Yes | Verifies `X-Razorpay-Signature` (HMAC-SHA256) |
| `STRIPE_WEBHOOK_SECRET` | Yes | Verifies `Stripe-Signature` |
| `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` | Yes | Razorpay API keys (for payment page tracing) |
| `GEMINI_API_KEY` | Optional | Primary AI email writer |
| `GROQ_API_KEY` | Optional | Backup AI email writer |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASS` / `SMTP_FROM` | Optional | Fallback sender if `GAS_MAIL_URL` is unset |
| `DRY_RUN` | Optional | `true` = log emails instead of sending |
| `PORT` | Optional | Defaults to `8080` |
| `PAGE_TRACE_WAIT_SECONDS` | Optional | Razorpay payment page trace poll wait (default 40) |
| `PAGE_TRACE_DELAY_SECONDS` | Optional | Razorpay payment page trace poll delay (default 2) |
| `DEBUG_SECRET` | Optional | Enables debug endpoints (`/debug/*`) |

If `GAS_MAIL_URL` is set, it takes precedence over SMTP. If no AI keys are set,
the CSV `email_subject`/`email_body` templates are used.

## Setting up the Google Apps Script

1. Open your Google Sheet ("NGO Donation Tracker") → **Extensions → Apps Script**.
2. Paste the contents of `google_apps_script_Code.gs`.
3. Set `SHEET_ID` at the top to your sheet's ID (from the URL).
4. **Project Settings → Script Properties** → add `GAS_MAIL_SECRET` matching
   your backend env var (default fallback: `my_mail_secret_123` — change it).
5. Run `authorizePermissions` once to grant Gmail/Drive/Sheets access.
6. **Deploy → New deployment → Web app**: execute as *Me*, access *Anyone*.
   Copy the `/exec` URL into `GAS_MAIL_URL`.
7. Run `setupTracker` once to create the tabs, headers, and chart.

## Webhook configuration

**Razorpay** (Dashboard → Settings → Webhooks):
- URL: `https://<your-app>/webhook/razorpay`
- Events: `payment.captured`, `payment_link.paid`, `order.paid`

Pass pillar info via Payment Link `notes`:
```json
{"pillar_code": "GS-25", "purpose": "Goshala A - Cow medical treatment", "donor_note": "...", "pan": "XXXXX1234X", "full_name": "..."}
```

**Stripe** (Dashboard → Developers → Webhooks):
- URL: `https://<your-app>/webhook/stripe`
- Event: `checkout.session.completed`

Pass pillar info via Checkout Session `metadata` (`pillar_code`, `purpose`,
`tax_id`) or collect a donor note via Checkout `custom_fields`.

## Receipt numbering

Receipts use sequential numbers `NGO-<YEAR>-<6-digit seq>` allocated atomically
in SQLite (`receipt_counters` table). Counters are per calendar year; gaps can
occur if a send fails after allocation, which is normal for audit trails.

Payment IDs are still stored in the sheet's `Payment ID` column for
gateway-side reconciliation — the receipt number is your official 80G record.

## Debug endpoints (when `DEBUG_SECRET` is set)

- `/debug/inspect/<payment_id>` — detailed Razorpay payment + order + payment link tracing
- `/debug/probe/<target>` — probe Razorpay payment links/payment pages by ID
- `/debug/events` — last 10 webhook events logged to SQLite
- `/debug/stamp/<payment_id>` — manually stamp a payment with pillar code + receipt number via Razorpay API

## Files

- `app.py` — Flask webhook service (signature verification, dedupe, routing,
  PDF generation, email dispatch, Razorpay API helpers, debug endpoints)
- `NGO_Campaign_Rules.csv` — pillar code → name/template mapping (edit to add pillars)
- `google_apps_script_Code.gs` — Gmail/Drive/Sheets automation
- `Dockerfile`, `requirements.txt` — container deployment
- `processed.db`, `receipts/` — created at runtime (gitignored)
