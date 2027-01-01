import base64
import csv
import hashlib
import hmac
import json
import os
import re
import smtplib
import sqlite3
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
import stripe
from flask import Flask, jsonify, request
from fpdf import FPDF

app = Flask(__name__)
RECEIPT_DIR = Path("receipts")
RECEIPT_DIR.mkdir(exist_ok=True)
DB_PATH = Path("processed.db")


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, created_at TEXT)")


def is_duplicate(payment_id: str) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("SELECT 1 FROM payments WHERE id = ?", (payment_id,))
        return cur.fetchone() is not None


def mark_processed(payment_id: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO payments (id, created_at) VALUES (?, ?)",
            (payment_id, datetime.now(timezone.utc).isoformat()),
        )


def set_payment_notes(payment_id: str, existing_notes, new_notes: dict) -> bool:
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    if not (key_id and key_secret and payment_id):
        return False
    merged = {**(existing_notes if isinstance(existing_notes, dict) else {}), **new_notes}
    auth = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        f"https://api.razorpay.com/v1/payments/{payment_id}",
        data=json.dumps({"notes": merged}).encode("utf-8"),
        headers={
            "content-type": "application/json",
            "authorization": f"Basic {auth}",
            "user-agent": "Mozilla/5.0",
        },
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception:
        return False


def _razorpay_get(path: str) -> dict:
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    if not (key_id and key_secret):
        return {}
    auth = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        f"https://api.razorpay.com/v1/{path}",
        headers={"authorization": f"Basic {auth}", "user-agent": "Mozilla/5.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}


def _description_from_obj(obj) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in ("description", "purpose", "campaign", "title"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    notes = obj.get("notes")
    if isinstance(notes, dict):
        for key in ("purpose", "campaign", "description", "campaign_desc", "title"):
            val = notes.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def trace_payment_description(payment_id: str, order_id: str) -> str:
    payment = _razorpay_get(f"payments/{payment_id}") if payment_id else {}
    desc = _description_from_obj(payment)
    notes = payment.get("notes") if isinstance(payment, dict) else None
    link_id = str(notes.get("payment_link_id") or notes.get("payment_link") or "") if isinstance(notes, dict) else ""
    if not desc and link_id:
        desc = _description_from_obj(_razorpay_get(f"payment_links/{link_id}"))
    if not desc and order_id:
        desc = _description_from_obj(_razorpay_get(f"orders/{order_id}"))
    return desc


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
        with urllib.request.urlopen(req, timeout=20) as resp:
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
                return caller(prompt, api_key)
            except Exception:
                pass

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
):
    if not payment_id or is_duplicate(payment_id):
        return {"status": "duplicate_ignored", "payment_id": payment_id}

    rules = load_rules()
    rule, campaign_desc = resolve_pillar(rules, explicit_code, raw_description)
    pillar = rule["pillar_name"]
    clean_name = (donor_name or "Devotee").strip()
    clean_note = (donor_note or "").strip()
    currency_upper = (currency or "INR").upper()
    amount_str = f"{amount_major:,.2f}" if amount_major % 1 else f"{int(amount_major):,}"
    formatted_amount = f"{currency_upper} {amount_str}"

    subject, body = generate_email_content(clean_name, formatted_amount, currency_upper, campaign_desc, clean_note, rule)
    final_desc = campaign_desc or pillar

    receipt_no = f"NGO-{datetime.now(timezone.utc).year}-{payment_id[-10:]}"
    pdf_path = RECEIPT_DIR / f"{receipt_no}.pdf"
    build_pdf(pdf_path, receipt_no, clean_name, donor_email, formatted_amount, pillar, final_desc, clean_note, tax_id)

    if donor_email:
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

    mark_processed(payment_id)
    return {
        "status": "processed",
        "receipt_no": receipt_no,
        "pillar_code": rule["pillar_code"],
        "pillar": pillar,
        "campaign": final_desc,
        "donor_note": clean_note,
    }


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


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
    if data.get("event") != "payment.captured":
        return jsonify({"status": "ignored"})

    entity = (((data.get("payload") or {}).get("payment") or {}).get("entity")) or {}
    notes = entity.get("notes") or {}
    explicit_code = notes.get("pillar_code") or notes.get("campaign_code") or ""
    raw_description = notes.get("purpose") or notes.get("campaign") or entity.get("description") or ""
    donor_note = (
        notes.get("donor_note")
        or notes.get("user_description")
        or notes.get("message")
        or notes.get("note")
        or notes.get("comments")
        or ""
    )
    if not raw_description:
        raw_description = trace_payment_description(entity.get("id", ""), entity.get("order_id") or "")

    result = process_donation(
        payment_id=entity.get("id", ""),
        amount_major=int(entity.get("amount", 0)) / 100.0,
        currency=entity.get("currency", "INR"),
        donor_email=entity.get("email", ""),
        donor_name=notes.get("full_name") or notes.get("name") or "Devotee",
        raw_description=raw_description,
        explicit_code=explicit_code,
        donor_note=donor_note,
        tax_id=notes.get("pan", ""),
    )
    if result.get("status") == "processed" and notes.get("pillar_code") != result.get("pillar_code"):
        set_payment_notes(entity.get("id", ""), notes, {"pillar_code": result["pillar_code"]})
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
