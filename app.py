import base64
import csv
import hashlib
import hmac
import json
import os
import re
import smtplib
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
import stripe
from flask import Flask, jsonify, request
from fpdf import FPDF

# ------------------------------------------------------------------ config ---

app = Flask(__name__)
RECEIPT_DIR = Path("receipts")
RECEIPT_DIR.mkdir(exist_ok=True)
DB_PATH = Path("processed.db")
API_BASE = "https://api.razorpay.com/v1"
# Razorpay attaches a captured payment to its Payment Page's payments[] a few
# seconds after the webhook fires; poll briefly before falling back to GC.
PAGE_TRACE_WAIT = float(os.getenv("PAGE_TRACE_WAIT_SECONDS", "40"))
PAGE_TRACE_DELAY = float(os.getenv("PAGE_TRACE_DELAY_SECONDS", "2"))


def _razorpay_keys() -> tuple:
    return (
        os.getenv("RAZORPAY_KEY_ID", "").strip(),
        os.getenv("RAZORPAY_KEY_SECRET", "").strip(),
    )


def _key_mode() -> str:
    key_id, _ = _razorpay_keys()
    if key_id.startswith("rzp_test_"):
        return "test"
    if key_id.startswith("rzp_live_"):
        return "live"
    return ""


# ----------------------------------------------------------------- storage ---


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, created_at TEXT)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS receipt_counters (year TEXT PRIMARY KEY, next_val INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS webhook_events ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, received_at TEXT, event TEXT, payment_id TEXT, payload TEXT)"
        )


def alloc_receipt_no() -> str:
    year = datetime.now(timezone.utc).year
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO receipt_counters (year, next_val) VALUES (?, 1)", (str(year),)
        )
        row = conn.execute(
            "UPDATE receipt_counters SET next_val = next_val + 1 WHERE year = ? RETURNING next_val",
            (str(year),),
        ).fetchone()
        conn.commit()
    return f"NGO-{year}-{row[0] - 1:06d}"


def record_event(event: str, payment_id: str, data: dict):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO webhook_events (received_at, event, payment_id, payload) VALUES (?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), event, payment_id, json.dumps(data)),
        )
        conn.execute(
            "DELETE FROM webhook_events WHERE id NOT IN "
            "(SELECT id FROM webhook_events ORDER BY id DESC LIMIT 20)"
        )


def claim_payment(payment_id: str) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO payments (id, created_at) VALUES (?, ?)",
            (payment_id, datetime.now(timezone.utc).isoformat()),
        )
        return cur.rowcount == 1


def release_payment(payment_id: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM payments WHERE id = ?", (payment_id,))


# ----------------------------------------------------------- razorpay api ---


def _razorpay_call(method: str, path: str, payload: dict = None, timeout: int = 8):
    """Returns (response_dict | None, network_failure, error_description)."""
    key_id, key_secret = _razorpay_keys()
    if not (key_id and key_secret):
        return None, True, "keys missing"
    auth = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
    headers = {"authorization": f"Basic {auth}", "user-agent": "Mozilla/5.0"}
    data = None
    if payload is not None:
        headers["content-type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(f"{API_BASE}/{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")), False, ""
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8")), False, ""
        except Exception:
            return None, False, f"HTTP {exc.code}"
    except Exception as exc:
        return None, True, str(exc)


def _razorpay_get(path: str, timeout: int = 8) -> dict:
    obj, network_failure, desc = _razorpay_call("GET", path, timeout=timeout)
    if obj is not None:
        return obj
    return {} if network_failure else {"error": {"description": desc}}


def _razorpay_patch(path: str, payload: dict, timeout: int = 10) -> dict:
    obj, _, desc = _razorpay_call("PATCH", path, payload, timeout=timeout)
    return obj if obj is not None else {"error": {"description": desc}}


def set_payment_notes(payment_id: str, existing_notes, new_notes: dict) -> bool:
    key_id, key_secret = _razorpay_keys()
    if not (key_id and key_secret and payment_id):
        return False
    merged = {**(existing_notes if isinstance(existing_notes, dict) else {}), **new_notes}
    obj = _razorpay_patch(f"payments/{payment_id}", {"notes": merged})
    return isinstance(obj, dict) and obj.get("id") == payment_id and "error" not in obj


# -------------------------------------------------------- payload parsing ---


def _clean_page_text(value) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except Exception:
            return text
        if isinstance(obj, dict):
            parts = [
                seg.get("insert", "")
                for seg in obj.get("value") or []
                if isinstance(seg, dict) and isinstance(seg.get("insert"), str)
            ]
            joined = " ".join(p.strip() for p in parts if p.strip()).strip()
            if joined:
                return joined
            meta = obj.get("metaText")
            if isinstance(meta, str) and meta.strip():
                return meta.strip()
    return text


def _valid_text(value) -> str:
    if not isinstance(value, str):
        return ""
    text = _clean_page_text(value)
    if not text or text.startswith("#"):
        return ""
    return text


def _page_title_and_desc(obj) -> tuple:
    if not isinstance(obj, dict):
        return "", ""
    title = _valid_text(obj.get("title")) or _valid_text(obj.get("name"))
    description = _valid_text(obj.get("description"))
    return title, description


def _description_from_obj(obj) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in ("description", "purpose", "campaign", "title"):
        text = _valid_text(obj.get(key))
        if text:
            return text
    notes = obj.get("notes")
    if isinstance(notes, dict):
        for key in ("purpose", "campaign", "description", "campaign_desc", "title"):
            text = _valid_text(notes.get(key))
            if text:
                return text
    return ""


def _pick_note(mapping, keys: tuple, default: str = ""):
    if not isinstance(mapping, dict):
        return default
    for key in keys:
        value = mapping.get(key)
        if value:
            return value
    return default


# ------------------------------------------------------ payment page trace ---


def _find_link_by_payment(payment_id: str, pages: int = 3) -> dict:
    skip = 0
    for _ in range(pages):
        listing = _razorpay_get(f"payment_links?count=100&skip={skip}")
        if not isinstance(listing, dict) or "error" in listing:
            return {}
        items = listing.get("items")
        if not isinstance(items, list) or not items:
            return {}
        for item in items:
            if not isinstance(item, dict):
                continue
            for pay in item.get("payments") or []:
                if isinstance(pay, dict) and payment_id in (pay.get("payment_id"), pay.get("id")):
                    return item
        if len(items) < 100:
            return {}
        skip += 100
    return {}


def _page_payment_ids(page_obj) -> list:
    pays = page_obj.get("payments") if isinstance(page_obj, dict) else None
    ids = []
    for pp in pays if isinstance(pays, list) else []:
        if isinstance(pp, dict):
            pid = pp.get("payment_id") or pp.get("id")
            if pid:
                ids.append(str(pid))
        elif isinstance(pp, str):
            ids.append(pp)
    return ids


def _find_page_by_payment(payment_id: str, max_pages: int = 25) -> dict:
    listing = _razorpay_get("payment_pages?count=100")
    items = listing.get("items") if isinstance(listing, dict) else None
    if not isinstance(items, list):
        return {}
    for page in items[:max_pages]:
        if not isinstance(page, dict) or not page.get("id"):
            continue
        if payment_id in _page_payment_ids(page):
            return page
        page_id = str(page["id"])
        detail = _razorpay_get(f"payment_pages/{page_id}/payments")
        if isinstance(detail, dict) and payment_id in _page_payment_ids(detail):
            return detail
    return {}


def trace_payment_page(payment_id: str, order_id: str, payment: dict = None, link_entity: dict = None) -> tuple:
    page_title, page_desc = _page_title_and_desc(link_entity)
    if payment is None:
        payment = _razorpay_get(f"payments/{payment_id}") if payment_id else {}
    notes = payment.get("notes") if isinstance(payment, dict) else None
    link_id = ""
    if isinstance(notes, dict):
        link_id = str(notes.get("payment_link_id") or notes.get("payment_link") or "")
    if isinstance(link_entity, dict) and link_entity.get("id"):
        link_id = link_id or str(link_entity.get("id"))
    if link_id and not (page_title and page_desc):
        t, d = _page_title_and_desc(_razorpay_get(f"payment_links/{link_id}"))
        page_title = page_title or t
        page_desc = page_desc or d

    desc = _description_from_obj(payment)
    if not desc:
        if not order_id and isinstance(payment, dict):
            order_id = str(payment.get("order_id") or "")
        if order_id:
            order = _razorpay_get(f"orders/{order_id}")
            desc = _description_from_obj(order)
            product_id = str(order.get("product_id") or "") if isinstance(order, dict) else ""
            if product_id and not (page_title and page_desc):
                for candidate in (f"plink_{product_id}", f"pl_{product_id}", product_id):
                    link_obj = _razorpay_get(f"payment_links/{candidate}")
                    if isinstance(link_obj, dict) and link_obj and "error" not in link_obj:
                        t, d = _page_title_and_desc(link_obj)
                        if t or d:
                            page_title = page_title or t
                            page_desc = page_desc or d
                            break
    if not (page_title and page_desc) and payment_id:
        page_obj = _find_page_by_payment(payment_id)
        if isinstance(page_obj, dict) and page_obj:
            t, d = _page_title_and_desc(page_obj)
            page_title = page_title or t
            page_desc = page_desc or d
    if not (page_title and page_desc) and payment_id:
        link_obj = _find_link_by_payment(payment_id)
        if isinstance(link_obj, dict) and link_obj:
            t, d = _page_title_and_desc(link_obj)
            page_title = page_title or t
            page_desc = page_desc or d
    return page_title, (page_desc or desc)


def _trace_until_found(payment_id: str, order_id: str, remote_payment: dict, link_entity: dict) -> tuple:
    page_title, page_desc = trace_payment_page(payment_id, order_id, remote_payment, link_entity)
    if page_title or page_desc:
        return page_title, page_desc
    deadline = time.monotonic() + PAGE_TRACE_WAIT
    delay = PAGE_TRACE_DELAY
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(delay, remaining))
        page_title, page_desc = trace_payment_page(payment_id, order_id, remote_payment, link_entity)
        if page_title or page_desc:
            return page_title, page_desc
        delay = min(delay * 2, 8)
    return page_title, page_desc


# ----------------------------------------------------------- pillar rules ---


def _norm_text(value: str, default: str) -> str:
    return (value or default).replace("\r\n", "\n").replace("\r", "\n").strip()


def load_rules(csv_path: str = "NGO_Campaign_Rules.csv") -> dict:
    rules = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            code = (row.get("pillar_code") or "").strip().upper()
            if code:
                rules[code] = {
                    "pillar_code": code,
                    "pillar_name": _norm_text(row.get("pillar_name"), "General Corpus"),
                    "email_subject": _norm_text(row.get("email_subject"), "Thank you for your donation").replace("\n", " "),
                    "email_body": _norm_text(row.get("email_body"), "Namaskaram {name}, thank you for your donation of {amount}."),
                }
    return rules


def _match_code(raw: str, rules: dict) -> str:
    code = (raw or "").strip().upper()
    if not code:
        return ""
    if code in rules:
        return code
    if re.split(r"[-_]", code)[0] in rules:
        return code
    if re.match(r"^([A-Za-z]{1,4})[0-9]*$", code) and code.rstrip("0123456789") in rules:
        return code
    return ""


def _code_from_text(text: str, rules: dict) -> str:
    for token in (text or "").split()[:4]:
        candidate = _match_code(token.strip(":|,[]()"), rules)
        if candidate:
            return candidate
    return ""


def resolve_pillar(rules: dict, explicit_code: str = "", raw_description: str = ""):
    clean_description = (raw_description or "").strip()
    code = _match_code(explicit_code, rules)

    bracket_tokens = re.findall(r"[\[(]([A-Za-z0-9_-]+)[\])]", clean_description)
    bracket_code = next((c for c in (_match_code(t, rules) for t in bracket_tokens) if c), "")
    if bracket_code:
        if not code:
            code = bracket_code
        clean_description = re.sub(r"[\[(][A-Za-z0-9_-]+[\])]", "", clean_description).strip(" -:|")

    if not code and clean_description:
        tokens = clean_description.split()
        for i, token in enumerate(tokens[:4]):
            candidate = _match_code(token.strip(":|,"), rules)
            if candidate:
                code = candidate
                clean_description = " ".join(t for j, t in enumerate(tokens) if j != i).strip(" -:|")
                break

    base_code = re.sub(r"[0-9]+$", "", re.split(r"[-_]", code)[0]) if code else ""
    rule = rules.get(code) or rules.get(base_code) or rules.get("GC") or {
        "pillar_code": "GC",
        "pillar_name": "General Corpus",
        "email_subject": "Thank you for your donation",
        "email_body": "Namaskaram {name}, thank you for your generous donation of {amount}.",
    }
    return rule, clean_description


# --------------------------------------------------------- receipt & email ---


def build_pdf(path: Path, receipt_no: str, donor_name: str, email: str, formatted_amount: str, pillar: str, campaign_desc: str, donor_note: str, tax_id: str):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "OFFICIAL DONATION RECEIPT", ln=True)
    pdf.set_font("Helvetica", "", 11)
    pdf.ln(4)
    lines = [
        f"Receipt No: {receipt_no}",
        f"Date: {datetime.now(timezone.utc).strftime('%d %b %Y')}",
        f"Donor Name: {donor_name}",
        f"Email: {email}",
        f"Tax ID / PAN: {tax_id or 'Not Provided'}",
        f"Pillar: {pillar}",
        f"Campaign / Purpose: {campaign_desc or pillar}",
        f"Amount Donated: {formatted_amount}",
    ]
    if donor_note:
        lines.append(f"Donor Note: {donor_note}")
    for line in lines:
        pdf.multi_cell(pdf.epw, 8, line, new_x="LMARGIN", new_y="NEXT")
    pdf.output(str(path))


def send_email(
    to_email: str,
    subject: str,
    body: str,
    attachment_path: Path,
    pillar: str = "General Corpus",
    payment_id: str = "",
    donor_name: str = "",
    amount_major: float = 0.0,
    currency: str = "INR",
    description: str = "",
    donor_note: str = "",
):
    if os.getenv("DRY_RUN", "false").lower() == "true":
        print(f"[DRY_RUN] To: {to_email} | Pillar: {pillar} | Subject: {subject}")
        return

    gas_url = os.getenv("GAS_MAIL_URL", "").strip()
    if gas_url:
        payload = json.dumps({
            "secret": os.getenv("GAS_MAIL_SECRET", ""),
            "to": to_email,
            "subject": subject,
            "body": body,
            "filename": attachment_path.name,
            "pdf_base64": base64.b64encode(attachment_path.read_bytes()).decode("ascii"),
            "pillar": pillar,
            "payment_id": payment_id,
            "donor_name": donor_name,
            "amount": amount_major,
            "currency": currency,
            "description": description,
            "donor_note": donor_note,
        }).encode("utf-8")
        req = urllib.request.Request(
            gas_url,
            data=payload,
            headers={"content-type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=55) as resp:
            reply = resp.read().decode("utf-8", "ignore").strip()
        if reply.lower() != "ok":
            raise RuntimeError(f"GAS mail relay rejected request: {reply[:200]}")
        return

    msg = EmailMessage()
    msg["From"] = os.environ["SMTP_FROM"]
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    msg.add_attachment(
        attachment_path.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename=attachment_path.name,
    )
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587"))) as s:
        s.starttls()
        s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
        s.send_message(msg)


def _call_gemini(prompt: str, api_key: str):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parsed = json.loads(data["candidates"][0]["content"]["parts"][0]["text"])
    return parsed["subject"].strip(), parsed["body"].strip()


def _call_groq(prompt: str, api_key: str):
    payload = json.dumps({
        "model": "openai/gpt-oss-20b",
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "temperature": 0.4,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=payload,
        headers={
            "authorization": f"Bearer {api_key}",
            "content-type": "application/json",
            "user-agent": "Mozilla/5.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parsed = json.loads(data["choices"][0]["message"]["content"])
    return parsed["subject"].strip(), parsed["body"].strip()


def generate_email_content(donor_name: str, formatted_amount: str, currency_upper: str, campaign_desc: str, donor_note: str, rule: dict):
    is_general = rule.get("pillar_code") == "GC"
    pillar_name = rule["pillar_name"]
    fallback_subject = (
        rule["email_subject"]
        .replace("{name}", donor_name)
        .replace("INR {amount}", formatted_amount)
        .replace("₹{amount}", formatted_amount)
        .replace("{amount}", formatted_amount)
        .replace("₹", f"{currency_upper} ")
    )
    if is_general and campaign_desc:
        fallback_subject = f"Dhanyavaadah for your generous contribution: {campaign_desc[:60]}"

    template = (
        rule["email_body"]
        .replace("{name}", donor_name)
        .replace("INR {amount}", formatted_amount)
        .replace("₹{amount}", formatted_amount)
        .replace("{amount}", formatted_amount)
        .replace("₹", f"{currency_upper} ")
    )
    campaign_value = campaign_desc or (pillar_name if not is_general else "our General Corpus")
    if "{campaign}" in template:
        template = template.replace("{campaign}", campaign_value)
    elif campaign_desc:
        template += f"\n\nCampaign / Purpose: {campaign_desc}"
    if "{note}" in template:
        template = template.replace("{note}", donor_note)
    elif donor_note:
        template += f"\nYour Note: {donor_note}"
    if not donor_note:
        template = re.sub(r"(?m)^[ \t]*Your Note:[ \t]*\r?\n?", "", template)
    fallback_body = re.sub(r"\n{3,}", "\n\n", template).strip()

    if not campaign_desc and not donor_note:
        return fallback_subject, fallback_body

    note_part = f" Donor's personal note: '{donor_note}'." if donor_note else ""
    style = (
        f"Write in a professional, traditional South Indian Brahmin (Vaidika) style: begin with 'Namaskaram {donor_name},' on its own line, "
        "use Sanskrit-derived terms such as dhanyavaadah, seva and kainkaryam naturally, invoke the grace of the Divine on the donor and family, "
        "and close with 'With pranams,' on its own line followed by 'NGO Receipts Team'."
    )
    if is_general and campaign_desc:
        prompt = (
            f"Write a respectful NGO donation email of three short paragraphs. {style} "
            f"The donor contributed {formatted_amount} for this stated purpose: '{campaign_desc}'.{note_part} "
            f"Write it personally around that described purpose, not as a generic thank-you note, and do not mention any fund or pillar name. "
            f"Return valid JSON only with keys 'subject' and 'body'."
        )
    else:
        prompt = (
            f"Write a respectful NGO donation thank-you email of three short paragraphs. {style} "
            f"The donor contributed {formatted_amount} under the pillar '{pillar_name}'. "
            f"Campaign support description: '{campaign_desc or pillar_name}'.{note_part} "
            f"Acknowledge both the specific campaign support description and the donor's personal note (if provided) naturally. "
            f"Return valid JSON only with keys 'subject' and 'body'."
        )

    for caller, env_var in ((_call_gemini, "GEMINI_API_KEY"), (_call_groq, "GROQ_API_KEY")):
        api_key = os.getenv(env_var, "").strip()
        if api_key:
            try:
                print(f"[AI] Trying {env_var}...")
                return caller(prompt, api_key)
            except Exception as e:
                print(f"[AI] {env_var} failed: {e}")
        else:
            print(f"[AI] {env_var} not set")

    print("[AI] All AI attempts failed, using CSV fallback")
    return fallback_subject, fallback_body


def extract_stripe_donor_note(session: dict, metadata: dict) -> str:
    note = (
        metadata.get("donor_note")
        or metadata.get("user_description")
        or metadata.get("message")
        or metadata.get("note")
        or ""
    ).strip()
    if note:
        return note
    for field in session.get("custom_fields") or []:
        text_val = ((field.get("text") or {}).get("value") or "").strip()
        if text_val:
            return text_val
    return ""


# --------------------------------------------------------------- pipeline ---


def process_donation(
    payment_id: str,
    amount_major: float,
    currency: str,
    donor_email: str,
    donor_name: str,
    raw_description: str,
    explicit_code: str = "",
    donor_note: str = "",
    tax_id: str = "",
    page_title: str = "",
):
    if not payment_id or not claim_payment(payment_id):
        return {"status": "duplicate_ignored", "payment_id": payment_id}

    try:
        rules = load_rules()
        title_code = _code_from_text(page_title, rules)
        rule, campaign_desc = resolve_pillar(rules, explicit_code or title_code, raw_description)
        if not campaign_desc and page_title:
            campaign_desc = page_title
            if title_code and page_title.upper().startswith(title_code.upper()):
                campaign_desc = page_title[len(title_code):].strip(" -:|,") or page_title
        pillar = rule["pillar_name"]
        clean_name = (donor_name or "Devotee").strip()
        clean_note = (donor_note or "").strip()
        currency_upper = (currency or "INR").upper()
        amount_str = f"{amount_major:,.2f}" if amount_major % 1 else f"{int(amount_major):,}"
        formatted_amount = f"{currency_upper} {amount_str}"

        subject, body = generate_email_content(clean_name, formatted_amount, currency_upper, campaign_desc, clean_note, rule)
        final_desc = campaign_desc or pillar

        receipt_no = alloc_receipt_no()
        pdf_path = RECEIPT_DIR / f"{receipt_no}.pdf"
        build_pdf(pdf_path, receipt_no, clean_name, donor_email, formatted_amount, pillar, final_desc, clean_note, tax_id)
    except Exception:
        release_payment(payment_id)
        raise

    if donor_email:
        try:
            send_email(
                donor_email,
                subject,
                body,
                pdf_path,
                pillar=pillar,
                payment_id=payment_id,
                donor_name=clean_name,
                amount_major=amount_major,
                currency=currency_upper,
                description=final_desc,
                donor_note=clean_note,
            )
        except Exception:
            # Keep the claim: the mail relay may have sent before the timeout
            # surfaced here. Releasing would let Razorpay retries resend.
            return {"status": "send_failed", "payment_id": payment_id}

    return {
        "status": "processed",
        "receipt_no": receipt_no,
        "pillar_code": rule["pillar_code"],
        "pillar": pillar,
        "campaign": final_desc,
        "donor_note": clean_note,
    }


# ----------------------------------------------------------------- routes ---


@app.get("/health")
def health():
    return jsonify({"status": "ok", "commit": os.getenv("RENDER_GIT_COMMIT", "")[:7]})


# -------------------------------------------------------- debug endpoints ---


def _debug_guard():
    secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    if secret and request.args.get("secret", "") != secret:
        return jsonify({"error": "forbidden"}), 403
    return None


@app.get("/debug/payment/<payment_id>")
def debug_payment(payment_id):
    blocked = _debug_guard()
    if blocked:
        return blocked
    key_id, key_secret = _razorpay_keys()
    info = {
        "keys_present": bool(key_id and key_secret),
        "key_mode": _key_mode(),
    }
    payment = _razorpay_get(f"payments/{payment_id}")
    if not (isinstance(payment, dict) and payment and "error" not in payment):
        info["payment_found"] = False
        err = payment.get("error") if isinstance(payment, dict) else None
        info["razorpay_error"] = (err or {}).get("description") if isinstance(err, dict) else ""
        return jsonify(info)
    info["payment_found"] = True
    info["payment_description"] = payment.get("description")
    info["payment_notes"] = payment.get("notes")
    info["payment_keys"] = sorted(payment.keys())
    info["payment_receipt"] = payment.get("receipt")
    order_id = str(payment.get("order_id") or "")
    info["payment_order_id"] = order_id
    order = _razorpay_get(f"orders/{order_id}") if order_id else {}
    order_ok = isinstance(order, dict) and order and "error" not in order
    info["order_found"] = order_ok
    if order_ok:
        info["order"] = {k: v for k, v in order.items() if k != "public_key"}
        info["order_product_id"] = order.get("product_id")
        info["order_product_type"] = order.get("product_type")
    else:
        err = order.get("error") if isinstance(order, dict) else None
        info["order_error"] = (err or {}).get("description") if isinstance(err, dict) else ""
    tried = []
    candidates = []
    if order_ok and order.get("product_id"):
        product_id = str(order.get("product_id"))
        candidates = [f"plink_{product_id}", f"pl_{product_id}", product_id]
    embedded = re.findall(r"\bpl_[A-Za-z0-9]+", json.dumps({"payment": payment, "order": order}))
    candidates += [c for c in dict.fromkeys(embedded) if c not in candidates]
    probes = [p.strip() for p in request.args.get("probe", "").split(",") if p.strip()]
    candidates += [p for p in probes if p not in candidates]
    for candidate in candidates:
        link_obj = _razorpay_get(f"payment_links/{candidate}")
        ok = isinstance(link_obj, dict) and link_obj and "error" not in link_obj
        tried.append({"id": candidate, "found": ok})
        if ok:
            t, d = _page_title_and_desc(link_obj)
            info["link_keys"] = sorted(link_obj.keys())
            info["link_title"] = t
            info["link_description"] = d
            break
    info["links_tried"] = tried
    probe_results = []
    for p in probes:
        for path in (f"payment_links/{p}", f"payment_links/{p}/payments"):
            obj = _razorpay_get(path)
            ok = isinstance(obj, dict) and bool(obj) and "error" not in obj
            entry = {"path": path, "found": ok}
            if not ok:
                err = obj.get("error") if isinstance(obj, dict) else None
                entry["error"] = (err or {}).get("description") if isinstance(err, dict) else ""
            elif path.endswith("/payments"):
                items = obj.get("items") if isinstance(obj, dict) else None
                entry["payment_ids"] = [
                    i.get("payment_id") or i.get("id") for i in (items or []) if isinstance(i, dict)
                ]
            else:
                entry["keys"] = sorted(obj.keys())
                entry["title"] = obj.get("title")
                entry["description"] = _valid_text(obj.get("description"))
            probe_results.append(entry)
    listing = _razorpay_get("payment_links?count=100")
    ok = isinstance(listing, dict) and listing and "error" not in listing
    items = listing.get("items") if ok else None
    err = listing.get("error") if isinstance(listing, dict) else None
    list_items = []
    for it in (items or []):
        if not isinstance(it, dict):
            continue
        pays = it.get("payments")
        pay_ids = [
            pp.get("payment_id") or pp.get("id") for pp in (pays or []) if isinstance(pp, dict)
        ]
        list_items.append({
            "id": it.get("id"),
            "type": it.get("type"),
            "title": it.get("title"),
            "desc": _valid_text(it.get("description"))[:80],
            "payments": pay_ids,
            "payments_field": pays is not None,
            "match": payment_id in pay_ids,
        })
    sample_keys = sorted(items[0].keys()) if items and isinstance(items[0], dict) else []
    info["payment_links_list"] = {
        "found": bool(ok),
        "error": (err or {}).get("description") if isinstance(err, dict) else "",
        "count": len(items or []),
        "item_keys": sample_keys,
        "matched": [i["id"] for i in list_items if i["match"]],
        "items": list_items,
    }
    info["probes"] = probe_results
    page_title, page_desc = trace_payment_page(payment_id, "", payment)
    info["trace_page_title"] = page_title
    info["trace_page_desc"] = page_desc
    return jsonify(info)


def _probe_summary(obj) -> dict:
    ok = isinstance(obj, dict) and bool(obj) and "error" not in obj
    entry = {"found": ok}
    if not ok:
        err = obj.get("error") if isinstance(obj, dict) else None
        entry["error"] = (err or {}).get("description") if isinstance(err, dict) else "empty response"
        return entry
    entry["keys"] = sorted(obj.keys())
    t, d = _page_title_and_desc(obj)
    if t:
        entry["title"] = t
    if d:
        entry["description"] = d
    items = obj.get("items")
    if isinstance(items, list):
        entry["item_count"] = len(items)
        entry["items"] = [
            {
                "id": it.get("id"),
                "payment_id": it.get("payment_id"),
                "type": it.get("type"),
                "title": it.get("title"),
                "desc": _valid_text(it.get("description"))[:80],
                "payments": [
                    pp.get("payment_id") or pp.get("id")
                    for pp in (it.get("payments") or [])
                    if isinstance(pp, dict)
                ],
            }
            for it in items if isinstance(it, dict)
        ][:20]
    if isinstance(obj.get("payments"), list):
        entry["payments"] = [
            pp.get("payment_id") or pp.get("id") if isinstance(pp, dict) else pp
            for pp in obj["payments"]
        ][:20]
    return entry


@app.get("/debug/probe/<target>")
def debug_probe(target):
    blocked = _debug_guard()
    if blocked:
        return blocked
    results = {}

    def run(label, path):
        results[label] = _probe_summary(_razorpay_get(path))

    run("payment_link", f"payment_links/{target}")
    run("payment_link_payments", f"payment_links/{target}/payments")
    run("payment_page", f"payment_pages/{target}")
    run("payment_page_payments", f"payment_pages/{target}/payments")
    run("payment_pages_list", "payment_pages?count=100")
    run("payment_pages_plain", "payment_pages")
    if target.startswith("pay_"):
        payment = _razorpay_get(f"payments/{target}")
        if isinstance(payment, dict) and payment and "error" not in payment:
            results["payment"] = {
                "found": True,
                "created_at": payment.get("created_at"),
                "description": payment.get("description"),
                "notes": payment.get("notes"),
                "order_id": payment.get("order_id"),
            }
            created = payment.get("created_at")
            now = int(datetime.now(timezone.utc).timestamp())
            frm = int(created) - 86400 if isinstance(created, (int, float)) else now - 7 * 86400
            run("links_by_payment_id", f"payment_links?payment_id={target}")
            run("links_by_date", f"payment_links?from={frm}&to={now}&count=100")
        else:
            results["payment"] = {"found": False}
    return jsonify({
        "target": target,
        "key_mode": _key_mode(),
        "results": results,
    })


@app.get("/debug/events")
def debug_events():
    blocked = _debug_guard()
    if blocked:
        return blocked
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT received_at, event, payment_id, payload FROM webhook_events ORDER BY id DESC LIMIT 10"
        ).fetchall()
    events = []
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except Exception:
            payload = {}
        events.append({
            "received_at": row["received_at"],
            "event": row["event"],
            "payment_id": row["payment_id"],
            "payload": payload,
        })
    return jsonify({"events": events})


@app.get("/debug/stamp/<payment_id>")
def debug_stamp(payment_id):
    blocked = _debug_guard()
    if blocked:
        return blocked
    payment = _razorpay_get(f"payments/{payment_id}")
    if not (isinstance(payment, dict) and payment and "error" not in payment):
        return jsonify({"payment_found": False})
    existing = payment.get("notes") if isinstance(payment.get("notes"), dict) else {}
    page_title, page_desc = trace_payment_page(payment_id, payment.get("order_id") or "", payment)
    rules = load_rules()
    candidate = _code_from_text(page_title, rules) or _code_from_text(page_desc, rules)
    rule, _ = resolve_pillar(rules, candidate, page_desc or page_title)
    code = rule.get("pillar_code") or "GC"
    receipt_no = alloc_receipt_no()
    obj = _razorpay_patch(
        f"payments/{payment_id}",
        {"notes": {**existing, "pillar_code": code, "receipt_no": receipt_no}},
    )
    ok = isinstance(obj, dict) and obj.get("id") == payment_id and "error" not in obj
    out = {
        "payment_found": True,
        "page_title": page_title,
        "pillar_code": code,
        "receipt_no": receipt_no,
        "stamp_ok": ok,
    }
    out["notes_after" if ok else "patch_response"] = obj.get("notes") if ok else obj
    return jsonify(out)


# --------------------------------------------------------------- webhooks ---


@app.post("/webhook/razorpay")
def razorpay_webhook():
    raw_body = request.get_data()
    secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    signature = request.headers.get("X-Razorpay-Signature", "")

    if secret:
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return jsonify({"error": "invalid signature"}), 400

    data = json.loads(raw_body.decode("utf-8"))
    if data.get("event") not in ("payment.captured", "payment_link.paid", "order.paid"):
        return jsonify({"status": "ignored"})

    payload = data.get("payload") or {}
    entity = ((payload.get("payment") or {}).get("entity")) or {}
    link_entity = ((payload.get("payment_link") or {}).get("entity")) or {}
    payment_id = entity.get("id", "")
    record_event(data.get("event", ""), payment_id or str(link_entity.get("id") or ""), data)
    if not payment_id:
        return jsonify({"status": "ignored"})

    notes = entity.get("notes") if isinstance(entity.get("notes"), dict) else {}
    remote_payment = _razorpay_get(f"payments/{payment_id}")
    remote_notes = remote_payment.get("notes") if isinstance(remote_payment, dict) else None
    if isinstance(remote_notes, dict) and remote_notes.get("receipt_no"):
        return jsonify({"status": "duplicate_ignored", "payment_id": payment_id}), 200

    explicit_code = _pick_note(notes, ("pillar_code", "campaign_code"))
    raw_description = (
        _pick_note(notes, ("purpose", "campaign"))
        or _valid_text(entity.get("description"))
        or ""
    )
    donor_note = _pick_note(
        notes, ("donor_note", "user_description", "message", "note", "comments")
    )
    page_title, page_desc = "", ""
    if not explicit_code or not raw_description:
        page_title, page_desc = _trace_until_found(
            payment_id, entity.get("order_id") or "", remote_payment, link_entity
        )
    if not raw_description:
        raw_description = page_desc

    result = process_donation(
        payment_id=payment_id,
        amount_major=int(entity.get("amount", 0)) / 100.0,
        currency=entity.get("currency", "INR"),
        donor_email=entity.get("email", ""),
        donor_name=_pick_note(notes, ("full_name", "name"), "Devotee"),
        raw_description=raw_description,
        explicit_code=explicit_code,
        donor_note=donor_note,
        tax_id=notes.get("pan", ""),
        page_title=page_title,
    )
    if result.get("status") == "processed":
        stamp = {"pillar_code": result["pillar_code"], "receipt_no": result["receipt_no"]}
        existing = remote_notes if isinstance(remote_notes, dict) else notes
        if existing.get("pillar_code") != stamp["pillar_code"] or existing.get("receipt_no") != stamp["receipt_no"]:
            set_payment_notes(payment_id, existing, stamp)
    return jsonify(result), 200


@app.post("/webhook/stripe")
def stripe_webhook():
    raw_body = request.get_data()
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    sig_header = request.headers.get("Stripe-Signature", "")

    try:
        if secret:
            event = stripe.Webhook.construct_event(raw_body, sig_header, secret)
        else:
            event = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return jsonify({"error": "invalid signature"}), 400

    if event.get("type") != "checkout.session.completed":
        return jsonify({"status": "ignored"})

    session = event["data"]["object"]
    customer = session.get("customer_details") or {}
    metadata = session.get("metadata") or {}
    explicit_code = metadata.get("pillar_code") or metadata.get("campaign_code") or ""
    raw_description = metadata.get("purpose") or metadata.get("campaign") or session.get("client_reference_id") or ""
    donor_note = extract_stripe_donor_note(session, metadata)

    result = process_donation(
        payment_id=session.get("payment_intent") or session.get("id", ""),
        amount_major=int(session.get("amount_total", 0)) / 100.0,
        currency=session.get("currency", "USD"),
        donor_email=customer.get("email") or session.get("customer_email") or "",
        donor_name=customer.get("name") or "Devotee",
        raw_description=raw_description,
        explicit_code=explicit_code,
        donor_note=donor_note,
        tax_id=metadata.get("tax_id", ""),
    )
    return jsonify(result), 200


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
