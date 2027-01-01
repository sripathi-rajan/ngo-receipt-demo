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
        self._orig_wait = (appmod.PAGE_TRACE_WAIT, appmod.PAGE_TRACE_DELAY)
        appmod.PAGE_TRACE_WAIT = 0
        appmod.PAGE_TRACE_DELAY = 0.02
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
        appmod.PAGE_TRACE_WAIT, appmod.PAGE_TRACE_DELAY = self._orig_wait
        self.tmp.cleanup()

    def pay(self, payment_id, description, notes=None, order_id=None, event="payment.captured", link_entity=None):
        entity = {
            "id": payment_id, "amount": 100, "currency": "INR", "email": "pathisri15@gmail.com",
            "description": description, "notes": notes if notes is not None else {},
        }
        if order_id:
            entity["order_id"] = order_id
        payload = {"payment": {"entity": entity}}
        if link_entity is not None:
            payload["payment_link"] = {"entity": link_entity}
        body = json.dumps({"event": event, "payload": payload}).encode("utf-8")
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
                ("notes stamp", stamp, (pid, {"pillar_code": code, "receipt_no": r.get("receipt_no")})),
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

        quill_list_desc = json.dumps({
            "value": [{"insert": "Support the veda classes by your contribution\n"}],
            "metaText": "Support the veda classes by your contribution. ",
        })
        def fake_get_list(path):
            if path == "payments/pay_trace_list":
                return {"id": "pay_trace_list", "description": None, "notes": {}}
            if path == "payment_links?count=100&skip=0":
                return {"items": [
                    {"id": "pl_other", "title": "Other page", "description": "x", "payments": [{"payment_id": "pay_other"}]},
                    {"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                     "description": quill_list_desc, "payments": [{"payment_id": "pay_trace_list"}]},
                ]}
            return {}
        appmod._razorpay_get = fake_get_list
        status, res = sb.pay("pay_trace_list", "", notes={})
        subj, _ = expected_email("GS", "Support the veda classes by your contribution", donor="Devotee")
        email = sb.emails[-1]
        verify("trace: payment -> payment_links list search -> page title+desc -> GS", [
            ("pillar_code", res["pillar_code"], "GS"),
            ("pillar", res["pillar"], PILLAR_NAMES["GS"]),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
        ], f"expected -> GS / '{PILLAR_NAMES['GS']}' / subject '{subj}'")

        def fake_get_page(path):
            if path == "payments/pay_trace_page":
                return {"id": "pay_trace_page", "description": None, "notes": {}}
            if path == "payment_pages?count=100":
                return {"entity": "collection", "count": 2, "items": [
                    {"id": "pl_other_page", "title": "Sri Perumal Temple Kainkaryam",
                     "description": "Om Namo Narayanaya", "type": "payment"},
                    {"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                     "description": "Support the veda classes by your contribution", "type": "payment"},
                ]}
            if path == "payment_pages/pl_other_page/payments":
                return {"id": "pl_other_page", "title": "Sri Perumal Temple Kainkaryam",
                        "description": "Om Namo Narayanaya",
                        "payments": [{"payment_id": "pay_someone_else"}]}
            if path == "payment_pages/pl_UJ6LM92atnLqUp/payments":
                return {"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                        "description": "Support the veda classes by your contribution",
                        "payments": [{"payment_id": "pay_trace_page"}]}
            return {}
        appmod._razorpay_get = fake_get_page
        status, res = sb.pay("pay_trace_page", "", notes={})
        subj, _ = expected_email("GS", "Support the veda classes by your contribution", donor="Devotee")
        email = sb.emails[-1]
        verify("trace: payment -> payment_pages list + page payments -> page title+desc -> GS", [
            ("pillar_code", res["pillar_code"], "GS"),
            ("pillar", res["pillar"], PILLAR_NAMES["GS"]),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
        ], f"expected -> GS / '{PILLAR_NAMES['GS']}' / subject '{subj}'")

        calls = {"n": 0}
        def fake_get_late(path):
            if path == "payments/pay_trace_late":
                return {"id": "pay_trace_late", "description": None, "notes": {}}
            if path == "payment_pages?count=100":
                return {"items": [{"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                                   "description": "Support the veda classes by your contribution"}]}
            if path == "payment_pages/pl_UJ6LM92atnLqUp/payments":
                calls["n"] += 1
                pays = [] if calls["n"] == 1 else [{"payment_id": "pay_trace_late"}]
                return {"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                        "description": "Support the veda classes by your contribution", "payments": pays}
            return {}
        appmod._razorpay_get = fake_get_late
        appmod.PAGE_TRACE_WAIT = 2
        try:
            status, res = sb.pay("pay_trace_late", "", notes={})
        finally:
            appmod.PAGE_TRACE_WAIT = 0
        subj, _ = expected_email("GS", "Support the veda classes by your contribution", donor="Devotee")
        email = sb.emails[-1]
        verify("trace retries until payment appears on page (async membership) -> GS", [
            ("pillar_code", res["pillar_code"], "GS"),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
            ("page payments polled", calls["n"] >= 2, True),
        ], f"expected -> first poll empty, second poll lists payment -> GS / subject '{subj}'")

        quill_desc = json.dumps({
            "value": [{"insert": "Support the veda classes by your contribution\n"}],
            "metaText": "Support the veda classes by your contribution. ",
        })
        live_page = {
            "id": "pl_UJ6LM92atnLqUp",
            "title": "GS-25 Gnaynam Series Class",
            "description": quill_desc,
        }

        def fake_get_page(path):
            if path in ("payments/pay_pp_gs", "payments/pay_pp_gs2"):
                return {"id": path.split("/")[-1], "description": None, "notes": {}, "order_id": "order_pp_gs"}
            if path == "orders/order_pp_gs":
                return {"id": "order_pp_gs", "product_id": "UJ6LM92atnLqUp", "product_type": "payment_link_v2"}
            if path == "payment_links/pl_UJ6LM92atnLqUp":
                return live_page
            return {}

        appmod._razorpay_get = fake_get_page
        status, res = sb.pay("pay_pp_gs", None, notes={"full_name": "Pathi"}, order_id="order_pp_gs")
        subj, body = expected_email("GS", "Support the veda classes by your contribution")
        email = sb.emails[-1]
        verify("Payment Page trace: payment -> order -> page title (GS-25) + description", [
            ("pillar_code", res["pillar_code"], "GS"),
            ("pillar", res["pillar"], "Gnanam Series Classes Vedic"),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
            ("email body", email["body"], body),
        ], f"expected -> GS from page title 'GS-25 Gnaynam Series Class', campaign from page description / subject '{subj}'")

        status, res = sb.pay("pay_pp_gs2", "#QflcnnZqCekuvL", notes={}, order_id="order_pp_gs")
        email = sb.emails[-1]
        verify("Payment Page trace ignores '#' placeholder payment description", [
            ("pillar_code", res["pillar_code"], "GS"),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
        ], "expected -> GS (not GC from '#Qfl...' placeholder)")

        def fake_get_plpaid(path):
            if path == "payments/pay_plpaid":
                return {"id": "pay_plpaid", "description": None, "notes": {}}
            if path == "payment_links/pl_UJ6LM92atnLqUp":
                return live_page
            if path == "payments/pay_pltitle":
                return {"id": "pay_pltitle", "description": None, "notes": {}}
            if path == "payment_links/pl_titleonly":
                return {"id": "pl_titleonly", "title": "G-25 Goshala A - Cow medical treatment", "description": None}
            return {}

        appmod._razorpay_get = fake_get_plpaid
        status, res = sb.pay(
            "pay_plpaid", "#QflcnnZqCekuvL", notes={},
            event="payment_link.paid",
            link_entity={"id": "pl_UJ6LM92atnLqUp", "description": quill_desc},
        )
        email = sb.emails[-1]
        verify("payment_link.paid event: page entity description + fetched title -> GS", [
            ("result.status", res.get("status"), "processed"),
            ("pillar_code", res["pillar_code"], "GS"),
            ("campaign", res["campaign"], "Support the veda classes by your contribution"),
            ("email subject", email["subject"], subj),
        ], "expected -> GS / campaign from page description, title fetched by page id")

        before = len(sb.emails)
        status, res = sb.pay("pay_plpaid", "#QflcnnZqCekuvL", notes={})
        verify("payment.captured after payment_link.paid is ignored (same payment)", [
            ("result.status", res.get("status"), "duplicate_ignored"),
            ("extra emails", len(sb.emails) - before, 0),
        ], "expected -> duplicate_ignored; both events cannot double-send")

        title_subj, title_body = expected_email("G", "Goshala A - Cow medical treatment", donor="Devotee")
        status, res = sb.pay(
            "pay_pltitle", None, notes={},
            event="payment_link.paid",
            link_entity={"id": "pl_titleonly", "title": "G-25 Goshala A - Cow medical treatment"},
        )
        email = sb.emails[-1]
        verify("Payment Page with title only: code and campaign from title", [
            ("pillar_code", res["pillar_code"], "G"),
            ("campaign", res["campaign"], "Goshala A - Cow medical treatment"),
            ("email subject", email["subject"], title_subj),
            ("email body", email["body"], title_body),
        ], f"expected -> G / campaign 'Goshala A - Cow medical treatment' / subject '{title_subj}'")

        appmod._razorpay_get = lambda path: {}
        status, res = sb.pay("pay_placeholder_only", "#QflcnnZqCekuvL", notes={}, order_id="order_missing")
        email = sb.emails[-1]
        verify("'#' placeholder with no page data falls back to GC template", [
            ("pillar_code", res["pillar_code"], "GC"),
            ("campaign", res["campaign"], "General Corpus"),
            ("email subject", email["subject"], "Dhanyavaadah for your generous contribution"),
            ("email body", email["body"], expected_gc_body("Devotee", "our General Corpus")),
        ], "expected -> GC template fallback, never '#Qfl...' as campaign")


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

        reentrant = []
        orig_send = appmod.send_email

        def send_with_retry(to_email, subject, body, attachment_path, **kw):
            orig_send(to_email, subject, body, attachment_path, **kw)
            if kw.get("payment_id") == "pay_race":
                reentrant.append(sb.pay("pay_race", "GS-25 Vedic class", notes={"full_name": "Pathi"}))

        appmod.send_email = send_with_retry
        try:
            status, res = sb.pay("pay_race", "GS-25 Vedic class", notes={"full_name": "Pathi"})
        finally:
            appmod.send_email = orig_send
        race_emails = [e for e in sb.emails if e.get("payment_id") == "pay_race"]
        verify("retry arriving mid-send is ignored (claim-before-send)", [
            ("first result", res.get("status"), "processed"),
            ("retry result", reentrant[0][1].get("status") if reentrant else None, "duplicate_ignored"),
            ("emails for payment", len(race_emails), 1),
        ], "expected -> processed once; retry during first send returns duplicate_ignored; 1 email")

        send_attempts = []

        def send_failing(to_email, subject, body, attachment_path, **kw):
            send_attempts.append(kw.get("payment_id"))
            raise TimeoutError("GAS relay timed out after sending")

        appmod.send_email = send_failing
        try:
            status, res = sb.pay("pay_timeout", "GS-25 Vedic class", notes={"full_name": "Pathi"})
        finally:
            appmod.send_email = orig_send
        status2, res2 = sb.pay("pay_timeout", "GS-25 Vedic class", notes={"full_name": "Pathi"})
        verify("send timeout keeps claim; Razorpay retry cannot resend", [
            ("first result.status", res.get("status"), "send_failed"),
            ("retry result.status", res2.get("status"), "duplicate_ignored"),
            ("send attempts", len(send_attempts), 1),
        ], "expected -> GAS called once even when slow relay times out; retries ignored")

        def fake_get_stamped(path):
            if path == "payments/pay_after_restart":
                return {"id": "pay_after_restart", "notes": {"pillar_code": "GS", "receipt_no": "NGO-2027-0000000001"}}
            return {}

        appmod._razorpay_get = fake_get_stamped
        before_emails = len(sb.emails)
        status, res = sb.pay("pay_after_restart", "GS-25 Vedic class", notes={"full_name": "Pathi"})
        appmod._razorpay_get = lambda path: {}
        verify("payment already stamped in Razorpay notes is ignored after DB loss", [
            ("result.status", res.get("status"), "duplicate_ignored"),
            ("extra emails", len(sb.emails) - before_emails, 0),
        ], "expected -> duplicate_ignored from notes.receipt_no even with empty local DB")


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
        def read(self): return json.dumps({"id": "pay_x", "notes": {"donor_note": "keep me", "pillar_code": "GS"}}).encode("utf-8")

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


def run_debug():
    print("\n=== 7. Debug endpoints: webhook event log + probe ===")
    with Sandbox() as sb:
        sb.pay("pay_dbg_1", "GS-25 Vedic class", notes={"full_name": "Pathi"})
        r = sb.client.get("/debug/events")
        data = r.get_json() or {}
        events = data.get("events") or []
        first = events[0] if events else {}
        payload = first.get("payload") or {}
        entity = (((payload.get("payload") or {}).get("payment") or {}).get("entity")) or {}
        verify("debug/events returns recorded webhook payloads", [
            ("http status", r.status_code, 200),
            ("latest event", first.get("event"), "payment.captured"),
            ("latest payment_id", first.get("payment_id"), "pay_dbg_1"),
            ("payload entity id", entity.get("id"), "pay_dbg_1"),
        ], "expected -> recent payment.captured event with full payload")

        def fake_get(path):
            if path == "payments/pay_dbg_1":
                return {"id": "pay_dbg_1", "created_at": 1798823920, "description": None, "notes": {}}
            if path == "payment_links/pl_UJ6LM92atnLqUp":
                return {
                    "id": "pl_UJ6LM92atnLqUp",
                    "title": "GS-25 Gnaynam Series Class",
                    "description": "Support the veda classes by your contribution",
                }
            if path == "payment_links/pl_UJ6LM92atnLqUp/payments":
                return {"items": [{"payment_id": "pay_dbg_1"}]}
            return {"error": {"description": "not found"}}
        appmod._razorpay_get = fake_get
        r = sb.client.get("/debug/probe/pl_UJ6LM92atnLqUp")
        res = (r.get_json() or {}).get("results") or {}
        link = res.get("payment_link") or {}
        pl_pays = res.get("payment_link_payments") or {}
        verify("debug/probe summarizes payment_link + its payments", [
            ("http status", r.status_code, 200),
            ("payment_link found", link.get("found"), True),
            ("payment_link title", link.get("title"), "GS-25 Gnaynam Series Class"),
            ("payment_link_payments found", pl_pays.get("found"), True),
            ("payment_link_payments first", (pl_pays.get("items") or [{}])[0].get("payment_id"), "pay_dbg_1"),
        ], "expected -> probe finds page title and payment under it")

        r = sb.client.get("/debug/probe/pay_dbg_1")
        res = (r.get_json() or {}).get("results") or {}
        verify("debug/probe with payment id tries payment-link filters", [
            ("http status", r.status_code, 200),
            ("payment found", (res.get("payment") or {}).get("found"), True),
            ("links_by_payment_id tried", "links_by_payment_id" in res, True),
            ("links_by_date tried", "links_by_date" in res, True),
        ], "expected -> pay_ probe includes payment + filtered link listings")

        def fake_get_stamp(path):
            if path == "payments/pay_dbg_1":
                return {"id": "pay_dbg_1", "description": None, "notes": {"email": "a@b.c"}, "order_id": "order_x"}
            if path == "orders/order_x":
                return {"id": "order_x"}
            if path == "payment_pages?count=100":
                return {"items": [{"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                                   "description": "Support the veda classes by your contribution"}]}
            if path == "payment_pages/pl_UJ6LM92atnLqUp/payments":
                return {"id": "pl_UJ6LM92atnLqUp", "title": "GS-25 Gnaynam Series Class",
                        "description": "Support the veda classes by your contribution",
                        "payments": [{"payment_id": "pay_dbg_1"}]}
            return {}
        appmod._razorpay_get = fake_get_stamp
        patched = {}
        orig_patch = appmod._razorpay_patch
        def fake_patch(path, payload, timeout=10):
            patched["path"] = path
            patched["payload"] = payload
            return {"id": "pay_dbg_1", "notes": payload["notes"]}
        appmod._razorpay_patch = fake_patch
        try:
            r = sb.client.get("/debug/stamp/pay_dbg_1")
        finally:
            appmod._razorpay_patch = orig_patch
        res = r.get_json() or {}
        notes_sent = (patched.get("payload") or {}).get("notes") or {}
        verify("debug/stamp traces page, stamps pillar_code + receipt_no", [
            ("http status", r.status_code, 200),
            ("stamp_ok", res.get("stamp_ok"), True),
            ("pillar_code", res.get("pillar_code"), "GS"),
            ("existing note kept", notes_sent.get("email"), "a@b.c"),
            ("receipt_no set", bool(notes_sent.get("receipt_no")), True),
        ], "expected -> PATCH merges GS stamp into notes")


def main():
    run_pillar_table()
    run_code_variants()
    run_gc_behaviour()
    run_trace()
    run_extras()
    run_csv_and_patch()
    run_debug()
    passed = sum(1 for r in results if r)
    failed = len(results) - passed
    print("\n" + "=" * 64)
    print(f"TOTAL: {passed + failed} cases | PASSED: {passed} | FAILED: {failed}")
    print("=" * 64)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
