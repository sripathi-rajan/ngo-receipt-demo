"""End-to-end pillar verification for the NGO donation backend.

Run from the repo root:  python test_pillars.py
Prints each case's expected output and PASS/FAIL; exits 0 only if all pass.
"""
import base64
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

os.environ["DRY_RUN"] = "true"
for _k in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "GAS_MAIL_URL", "GEMINI_API_KEY", "GROQ_API_KEY"):
    os.environ.pop(_k, None)

import app as appmod

PILLAR_NAMES = {
    "GC": "General Corpus",
    "YS": "Yagna Support",
    "G": "Goshalai Support",
    "GS": "Gnanam Series Classes Vedic",
    "ES": "Education Support",
    "HC": "Health Care",
    "VS": "Vedapatashala Support",
    "MS": "Marriage Support",
    "DW": "Destitute Women Empowerment",
    "LR": "Last Rites Support",
    "DU": "Dharma Samashti Upanayanam",
}

PILLAR_TITLES = [
    ("GC", "GC General Corpus donation", "General Corpus donation"),
    ("YS", "YS-25 Yagna 2027", "Yagna 2027"),
    ("G", "G-25 Goshala A - Cow medical treatment", "Goshala A - Cow medical treatment"),
    ("GS", "GS-25 Gnaynam Series Class", "Gnaynam Series Class"),
    ("ES", "ES12 School and college corpus", "School and college corpus"),
    ("HC", "HC Health camp 2027", "Health camp 2027"),
    ("VS", "VS25 Vedapatashala corpus", "Vedapatashala corpus"),
    ("MS", "MS-7 Wedding aid", "Wedding aid"),
    ("DW", "DW25 Women skill training", "Women skill training"),
    ("LR", "LR Last rites seva", "Last rites seva"),
    ("DU", "DU-25 Upanayanam 2027", "Upanayanam 2027"),
]

results = []


DEFAULT_CLOSING = "May the grace of the Divine bless you and your family with health, prosperity and peace."
SIGN_OFF = "With pranams,\nNGO Receipts Team"

PILLAR_THANKS = {
    "YS": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Yagna Support. Your offering sustains the sacred Vaidika Yagnas performed for the welfare of all beings and the harmony of the world.",
    "G": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Goshalai Support. Your offering provides loving care, nourishment and protection to the cows of our Goshala, a karma deeply revered in our Dharma as Gau Seva.",
    "GS": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Gnanam Series Classes Vedic. Your offering nurtures the study and teaching of our sacred Vedic Slokhams, guiding the younger generation in our timeless Vaidika heritage.",
    "ES": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Education Support. Your offering helps provide school and college education to deserving students, nurturing knowledge, discipline and character.",
    "HC": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Health Care. Your offering supports medical care and health initiatives for the deserving, following the noble dharma of service to the ailing.",
    "VS": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Vedapatashala Support. Your offering sustains the ancient Gurukula tradition of our Vedapatashala, preserving the recitation and study of the Vedas for generations to come.",
    "MS": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Marriage Support. Your offering helps deserving families conduct traditional Vaidika weddings in accordance with our sacred customs.",
    "DW": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Destitute Women Empowerment. Your offering provides shelter, education, healthcare and skill training to women in need, upholding their dignity and self-reliance.",
    "LR": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Last Rites Support. Your offering supports the performance of the last rites and Emakriyae for the departed, a sacred Pitru Karyam ordained by our tradition.",
    "DU": "We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards Dharma Samashti Upanayanam. Your offering helps perform the sacred Upanayanam Samskara for young boys, initiating them into Vaidika learning and Dharma.",
}

PILLAR_CLOSINGS = {
    "YS": "May the blessings of the Yagna Devatas and the grace of the Divine be with you and your family.",
    "GS": "May the grace of the Divine and the blessings of the Guru parampara be with you and your family.",
    "VS": "May the grace of the Divine and the blessings of the Veda Mata be with you and your family.",
    "LR": "May the grace of the Divine bless the departed soul with peace and your family with strength and prosperity.",
}


def expected_gc_body(donor="Pathi", campaign="General Corpus", amount="INR 1"):
    return (
        f"Namaskaram {donor},\n\n"
        f"We offer our heartfelt dhanyavaadah for your generous contribution of {amount} towards {campaign}. "
        "Your offering is received with reverence and will be devoted wholeheartedly to the sacred purpose you have chosen.\n\n"
        f"{DEFAULT_CLOSING}\n\n{SIGN_OFF}"
    )


def expected_email(code, campaign, donor="Pathi", amount="INR 1"):
    if code == "GC":
        subject = f"Dhanyavaadah for your generous contribution: {campaign[:60]}"
        return subject, expected_gc_body(donor, campaign, amount)
    name = PILLAR_NAMES[code]
    subject = f"Dhanyavaadah for your contribution towards {name}"
    body = (
        f"Namaskaram {donor},\n\n"
        f"{PILLAR_THANKS[code].format(amount=amount)}\n\n"
        f"Campaign / Purpose: {campaign}\n\n"
        f"{PILLAR_CLOSINGS.get(code, DEFAULT_CLOSING)}\n\n{SIGN_OFF}"
    )
    return subject, body


def verify(label, checks, detail=""):
    bad = [(k, a, e) for k, a, e in checks if a != e]
    if bad:
        results.append(False)
        print(f"[FAIL] {label}")
        for k, a, e in bad:
            print(f"        {k}:")
            print(f"            expected: {e!r}")
            print(f"            actual:   {a!r}")
    else:
        results.append(True)
        print(f"[PASS] {label}")
        if detail:
            for line in detail.splitlines():
                print(f"       {line}")


class Sandbox:
    """Isolated temp DB + receipts dir, captured email/PDF/stamp calls."""

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        appmod.DB_PATH = Path(self.tmp.name) / "processed.db"
        appmod.RECEIPT_DIR = Path(self.tmp.name) / "receipts"
        appmod.RECEIPT_DIR.mkdir()
        appmod.init_db()
        self.emails = []
        self.stamps = []
        self.pdfs = []
        self._orig = (appmod.send_email, appmod.set_payment_notes, appmod.build_pdf, appmod._razorpay_get)
        orig_send, orig_notes, orig_pdf, orig_get = self._orig

        def send(to_email, subject, body, attachment_path, **kw):
            self.emails.append({"to": to_email, "subject": subject, "body": body, "attachment": Path(attachment_path), **kw})

        def notes(pid, existing, new):
            self.stamps.append((pid, new))
            return True

        def pdf(path, receipt_no, donor_name, email, formatted_amount, pillar, campaign_desc, donor_note, tax_id):
            self.pdfs.append({
                "path": Path(path), "receipt_no": receipt_no, "donor_name": donor_name, "email": email,
                "formatted_amount": formatted_amount, "pillar": pillar, "campaign": campaign_desc, "donor_note": donor_note,
            })
            return orig_pdf(path, receipt_no, donor_name, email, formatted_amount, pillar, campaign_desc, donor_note, tax_id)

        appmod.send_email = send
        appmod.set_payment_notes = notes
        appmod.build_pdf = pdf
        appmod._razorpay_get = lambda path: {}
        self.client = appmod.app.test_client()
        return self

    def __exit__(self, *a):
        appmod.send_email, appmod.set_payment_notes, appmod.build_pdf, appmod._razorpay_get = self._orig
        self.tmp.cleanup()

    def pay(self, payment_id, description, notes=None, order_id=None):
        entity = {
            "id": payment_id, "amount": 100, "currency": "INR", "email": "pathisri15@gmail.com",
            "description": description, "notes": notes if notes is not None else {},
        }
        if order_id:
            entity["order_id"] = order_id
        body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": entity}}}).encode("utf-8")
        r = self.client.post("/webhook/razorpay", data=body, content_type="application/json")
        return r.status_code, r.get_json()


def run_pillar_table():
    print("\n=== 1. All 11 pillars: webhook -> routing, email, PDF, notes stamp ===")
    with Sandbox() as sb:
        for code, title, campaign in PILLAR_TITLES:
            pid = f"pay_pillar_{code}"
            status, res = sb.pay(pid, title, notes={"full_name": "Pathi"})
            subject, body = expected_email(code, campaign)
            email = sb.emails[-1] if sb.emails else {}
            pdf = sb.pdfs[-1] if sb.pdfs else {}
            pdf_path = pdf.get("path")
            pdf_bytes = pdf_path.stat().st_size if pdf_path and pdf_path.exists() else 0
            stamp = sb.stamps[-1] if sb.stamps else None
            r = res or {}
            checks = [
                ("http status", status, 200),
                ("result.status", r.get("status"), "processed"),
                ("pillar_code", r.get("pillar_code"), code),
                ("pillar name", r.get("pillar"), PILLAR_NAMES[code]),
                ("campaign", r.get("campaign"), campaign),
                ("email to", email.get("to"), "pathisri15@gmail.com"),
                ("email subject", email.get("subject"), subject),
                ("email body", email.get("body"), body),
                ("pdf pillar", pdf.get("pillar"), PILLAR_NAMES[code]),
                ("pdf campaign", pdf.get("campaign"), campaign),
                ("pdf amount", pdf.get("formatted_amount"), "INR 1"),
                ("pdf donor", pdf.get("donor_name"), "Pathi"),
                ("pdf file written", pdf_bytes > 0, True),
                ("notes stamp", stamp, (pid, {"pillar_code": code})),
            ]
            detail = (
                f"expected -> code={code}, pillar='{PILLAR_NAMES[code]}', campaign='{campaign}'\n"
                f"            subject='{subject}'\n"
                f"            body='{body}'"
            )
            verify(f"{code}: title='{title}'", checks, detail)


def run_code_variants():
    print("\n=== 2. Code syntax variants (notes label, brackets, underscore, 'Pay for' title) ===")
    cases = [
        ("explicit notes.pillar_code=VS25 beats plain description", "pay_var_note", "General donation", {"pillar_code": "VS25", "full_name": "Pathi"}, "VS", "General donation"),
        ("bracketed [G]", "pay_var_bracket", "[G] Goshala feed", {"full_name": "Pathi"}, "G", "Goshala feed"),
        ("parenthesised (GS-25)", "pay_var_paren", "(GS-25) Vedic class", {"full_name": "Pathi"}, "GS", "Vedic class"),
        ("underscore GS_25", "pay_var_under", "GS_25 Vedic slokham", {"full_name": "Pathi"}, "GS", "Vedic slokham"),
        ("mid-prefix 'Pay for GS-25 ...'", "pay_var_payfor", "Pay for GS-25 Gnaynam Series Class", {"full_name": "Pathi"}, "GS", "Pay for Gnaynam Series Class"),
    ]
    with Sandbox() as sb:
        for label, pid, desc, notes, exp_code, exp_campaign in cases:
            status, res = sb.pay(pid, desc, notes=notes)
            subject, body = expected_email(exp_code, exp_campaign)
            email = sb.emails[-1] if sb.emails else {}
            r = res or {}
            checks = [
                ("http status", status, 200),
                ("pillar_code", r.get("pillar_code"), exp_code),
                ("pillar", r.get("pillar"), PILLAR_NAMES[exp_code]),
                ("campaign", r.get("campaign"), exp_campaign),
                ("email subject", email.get("subject"), subject),
                ("email body", email.get("body"), body),
            ]
            verify(label, checks, f"expected -> {exp_code} / '{PILLAR_NAMES[exp_code]}' / campaign '{exp_campaign}' / subject '{subject}'")


def run_gc_behaviour():
    print("\n=== 3. General-purpose (GC): description-driven email, no keyword guessing ===")
    with Sandbox() as sb:
        status, res = sb.pay("pay_gc_veda", "Support the veda classes by your contribution", notes={"full_name": "Pathi"})
        subj, body = expected_email("GC", "Support the veda classes by your contribution")
        email = sb.emails[-1]
        verify("GC keeps plain description and writes email from it", [
            ("pillar_code", res["pillar_code"], "GC"),
            ("pillar", res["pillar"], "General Corpus"),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
            ("email body", email["body"], body),
            ("mentions 'General Corpus' in body", "General Corpus" in email["body"], False),
        ], f"expected -> GC / subject '{subj}' / body '{body}'")

        for i, desc in enumerate(["Goshala A - Cow medical treatment", "Gnanam series classes", "ZZ-25 Unknown campaign"]):
            status, res = sb.pay(f"pay_gc_plain_{i}", desc, notes={"full_name": "Pathi"})
            subj, _ = expected_email("GC", desc)
            email = sb.emails[-1]
            verify(f"plain words stay GC: '{desc}'", [
                ("pillar_code", res["pillar_code"], "GC"),
                ("campaign", res["campaign"], desc),
                ("email subject", email["subject"], subj),
            ], f"expected -> GC / campaign '{desc}' / subject '{subj}'")

        status, res = sb.pay("pay_gc_empty", "", notes={})
        email = sb.emails[-1]
        verify("GC with no description anywhere uses template fallback", [
            ("pillar_code", res["pillar_code"], "GC"),
            ("campaign", res["campaign"], "General Corpus"),
            ("email subject", email["subject"], "Dhanyavaadah for your generous contribution"),
            ("email body", email["body"], expected_gc_body("Devotee", "our General Corpus")),
        ], "expected -> GC template fallback with donor 'Devotee' and campaign 'our General Corpus'")


def run_trace():
    print("\n=== 4. Description traced via Razorpay API when webhook has none ===")
    with Sandbox() as sb:
        def fake_get(path):
            if path == "payments/pay_trace_order":
                return {"id": "pay_trace_order", "description": None, "notes": {}}
            if path == "orders/order_trace":
                return {"id": "order_trace", "notes": {"purpose": "Annadanam meal seva"}}
            return {}
        appmod._razorpay_get = fake_get
        status, res = sb.pay("pay_trace_order", "", notes={}, order_id="order_trace")
        subj, body = expected_email("GC", "Annadanam meal seva", donor="Devotee")
        email = sb.emails[-1]
        verify("trace: payment -> order notes purpose", [
            ("pillar_code", res["pillar_code"], "GC"),
            ("campaign", res["campaign"], "Annadanam meal seva"),
            ("email subject", email["subject"], subj),
            ("email body", email["body"], body),
        ], f"expected -> GC / campaign 'Annadanam meal seva' / subject '{subj}'")

        def fake_get_link(path):
            if path == "payments/pay_trace_link":
                return {"id": "pay_trace_link", "description": None, "notes": {"payment_link_id": "plink_x"}}
            if path == "payment_links/plink_x":
                return {"id": "plink_x", "description": "Goshala B - Cow shelter repair"}
            return {}
        appmod._razorpay_get = fake_get_link
        status, res = sb.pay("pay_trace_link", "", notes={})
        subj, _ = expected_email("GC", "Goshala B - Cow shelter repair", donor="Devotee")
        email = sb.emails[-1]
        verify("trace: payment -> payment link description", [
            ("campaign", res["campaign"], "Goshala B - Cow shelter repair"),
            ("email subject", email["subject"], subj),
        ], f"expected -> GC / campaign 'Goshala B - Cow shelter repair' / subject '{subj}'")


def run_extras():
    print("\n=== 5. Donor note, missing name, duplicate replay ===")
    with Sandbox() as sb:
        status, res = sb.pay("pay_extra_note", "VS25 Vedapatashala", notes={"full_name": "Pathi", "donor_note": "For my guru"})
        email = sb.emails[-1]
        pdf = sb.pdfs[-1]
        expected_body = (
            "Namaskaram Pathi,\n\n"
            + PILLAR_THANKS["VS"].format(amount="INR 1")
            + "\n\nCampaign / Purpose: Vedapatashala\nYour Note: For my guru\n\n"
            + PILLAR_CLOSINGS["VS"]
            + "\n\n"
            + SIGN_OFF
        )
        verify("donor note carried to email and PDF", [
            ("pillar_code", res["pillar_code"], "VS"),
            ("email body", email["body"], expected_body),
            ("pdf donor_note", pdf.get("donor_note"), "For my guru"),
        ], "expected -> VS, body carries 'Campaign / Purpose: Vedapatashala' then 'Your Note: For my guru', PDF has Donor Note")

        status, res = sb.pay("pay_extra_noname", "GS-25 Vedic class", notes={})
        email = sb.emails[-1]
        expected_body = (
            "Namaskaram Devotee,\n\n"
            + PILLAR_THANKS["GS"].format(amount="INR 1")
            + "\n\nCampaign / Purpose: Vedic class\n\n"
            + PILLAR_CLOSINGS["GS"]
            + "\n\n"
            + SIGN_OFF
        )
        verify("missing donor name falls back to 'Devotee'", [
            ("pillar_code", res["pillar_code"], "GS"),
            ("email body", email["body"], expected_body),
        ], "expected -> GS email starts 'Namaskaram Devotee,'")

        before_emails, before_stamps, before_pdfs = len(sb.emails), len(sb.stamps), len(sb.pdfs)
        status, res = sb.pay("pay_extra_noname", "GS-25 Vedic class", notes={})
        verify("duplicate webhook is ignored", [
            ("result.status", res.get("status"), "duplicate_ignored"),
            ("extra emails", len(sb.emails) - before_emails, 0),
            ("extra PDFs", len(sb.pdfs) - before_pdfs, 0),
            ("extra stamps", len(sb.stamps) - before_stamps, 0),
        ], "expected -> duplicate_ignored, no second email/PDF/stamp")


def run_csv_and_patch():
    print("\n=== 6. CSV rules integrity + Razorpay notes PATCH ===")
    rules = appmod.load_rules()
    checks = [
        ("rule count", len(rules), 11),
        ("codes", sorted(rules), sorted(PILLAR_NAMES)),
    ]
    for code, name in PILLAR_NAMES.items():
        rule = rules.get(code, {})
        checks.append((f"{code} pillar_name", rule.get("pillar_name"), name))
        body = rule.get("email_body", "")
        checks.append((f"{code} body complete", ("{name}" in body and "{amount}" in body and len(body) > 40), True))
        checks.append((f"{code} subject set", bool(rule.get("email_subject")), True))
    verify("CSV holds all 11 pillars with complete templates", checks)

    captured = {}

    class FakeResp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    orig_urlopen = urllib.request.urlopen
    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["method"] = req.get_method()
        captured["auth"] = req.headers.get("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResp()

    urllib.request.urlopen = fake_urlopen
    os.environ["RAZORPAY_KEY_ID"] = "rzp_test_kid"
    os.environ["RAZORPAY_KEY_SECRET"] = "test_secret"
    try:
        ok = appmod.set_payment_notes("pay_x", {"donor_note": "keep me"}, {"pillar_code": "GS"})
    finally:
        urllib.request.urlopen = orig_urlopen
        os.environ.pop("RAZORPAY_KEY_ID", None)
        os.environ.pop("RAZORPAY_KEY_SECRET", None)
    expected_auth = "Basic " + base64.b64encode(b"rzp_test_kid:test_secret").decode("ascii")
    verify("Update Payment PATCH builds correct request", [
        ("returned", ok, True),
        ("url", captured.get("url"), "https://api.razorpay.com/v1/payments/pay_x"),
        ("method", captured.get("method"), "PATCH"),
        ("auth", captured.get("auth"), expected_auth),
        ("body", captured.get("body"), {"notes": {"donor_note": "keep me", "pillar_code": "GS"}}),
    ], "expected -> PATCH /v1/payments/pay_x with merged notes {'donor_note': ..., 'pillar_code': 'GS'}")

    verify("notes stamp skipped without API keys", [
        ("result", appmod.set_payment_notes("pay_x", {}, {"pillar_code": "GS"}), False),
    ], "expected -> False (no-op without RAZORPAY_KEY_ID/SECRET)")


def main():
    run_pillar_table()
    run_code_variants()
    run_gc_behaviour()
    run_trace()
    run_extras()
    run_csv_and_patch()
    passed = sum(1 for r in results if r)
    failed = len(results) - passed
    print("\n" + "=" * 64)
    print(f"TOTAL: {passed + failed} cases | PASSED: {passed} | FAILED: {failed}")
    print("=" * 64)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
