"""
Test script for NGO Receipt System
Tests all 11 pillars and edge cases without webhook signature verification
"""

import json
import sys
from pathlib import Path

# Add parent directory to path to import app
sys.path.insert(0, str(Path(__file__).parent.parent))

from app import (
    process_donation,
    load_rules,
    resolve_pillar,
    build_pdf,
    generate_email_content,
    RECEIPT_DIR,
)


def print_test_header(test_name):
    """Print test header"""
    print(f"\n{'='*60}")
    print(f"TEST: {test_name}")
    print(f"{'='*60}")


def print_result(result):
    """Print test result"""
    print(f"Status: {result.get('status')}")
    if result.get('status') == 'processed':
        print(f"Receipt No: {result.get('receipt_no')}")
        print(f"Pillar Code: {result.get('pillar_code')}")
        print(f"Pillar Name: {result.get('pillar')}")
        print(f"Campaign: {result.get('campaign')}")
        print(f"Donor Note: {result.get('donor_note')}")
    print()


def test_pillar(code, name, description):
    """Test a specific pillar"""
    print_test_header(f"Pillar: {name} ({code})")
    
    # First test email generation
    rules = load_rules()
    rule, campaign_desc = resolve_pillar(rules, code, description)
    pillar = rule["pillar_name"]
    
    subject, body = generate_email_content(
        donor_name="Test Devotee",
        formatted_amount="INR 1,000",
        currency_upper="INR",
        campaign_desc=campaign_desc,
        donor_note=f"Test donation for {name}",
        rule=rule
    )
    
    print(f"EMAIL SUBJECT:\n{subject}")
    print(f"\nEMAIL BODY:\n{body}")
    print()
    
    # Then process donation
    result = process_donation(
        payment_id=f"pay_test_{code}",
        amount_major=1000,
        currency="INR",
        donor_email="test@example.com",
        donor_name="Test Devotee",
        raw_description=description,
        explicit_code=code,
        donor_note=f"Test donation for {name}",
        tax_id="XXXXX1234X",
    )
    print_result(result)
    return result


def test_edge_case(name, payment_id, **kwargs):
    """Test an edge case"""
    print_test_header(f"Edge Case: {name}")
    
    # Test email generation
    rules = load_rules()
    explicit_code = kwargs.get('explicit_code', '')
    raw_description = kwargs.get('raw_description', 'Test description')
    rule, campaign_desc = resolve_pillar(rules, explicit_code, raw_description)
    
    subject, body = generate_email_content(
        donor_name=kwargs.get('donor_name', 'Test Devotee'),
        formatted_amount="INR 1,000",
        currency_upper=kwargs.get('currency', 'INR'),
        campaign_desc=campaign_desc,
        donor_note=kwargs.get('donor_note', ''),
        rule=rule
    )
    
    print(f"EMAIL SUBJECT:\n{subject}")
    print(f"\nEMAIL BODY:\n{body}")
    print()
    
    # Then process donation
    result = process_donation(
        payment_id=payment_id,
        amount_major=kwargs.get('amount', 1000),
        currency=kwargs.get('currency', 'INR'),
        donor_email=kwargs.get('donor_email', 'test@example.com'),
        donor_name=kwargs.get('donor_name', 'Test Devotee'),
        raw_description=raw_description,
        explicit_code=explicit_code,
        donor_note=kwargs.get('donor_note', ''),
        tax_id=kwargs.get('tax_id', ''),
    )
    print_result(result)
    return result


def run_all_tests():
    """Run all test cases"""
    rules = load_rules()
    print(f"Loaded {len(rules)} pillar rules from CSV")

    results = []

    # Test 1-11: All 11 pillars
    print("\n" + "="*60)
    print("TESTING ALL 11 PILLARS")
    print("="*60)

    test_cases = [
        ("GC", "General Corpus", "General donation"),
        ("YS", "Yagna Support", "Yagna fire ritual for welfare"),
        ("G", "Goshalai Support", "Goshala A - Cow shelter"),
        ("GS", "Gnanam Series Classes Vedic", "Vedic education classes"),
        ("ES", "Education Support", "School education corpus"),
        ("HC", "Health Care", "Health initiatives fund"),
        ("VS", "Vedapatashala Support", "Vedapatashala corpus"),
        ("MS", "Marriage Support", "Traditional wedding aid"),
        ("DW", "Destitute Women Empowerment", "Shelter and skills training"),
        ("LR", "Last Rites Support", "Last Rites and Emakriyae"),
        ("DU", "Dharma Samashti Upanayanam", "Upanayanam ceremony fund"),
    ]

    for code, name, description in test_cases:
        result = test_pillar(code, name, description)
        results.append((f"Pillar {code}", result))

    # Test 12-20: Edge cases
    print("\n" + "="*60)
    print("TESTING EDGE CASES")
    print("="*60)

    # Edge case 1: No pillar code (should fallback to GC)
    results.append((
        "No pillar code",
        test_edge_case(
            "No pillar code",
            "pay_test_edge_1",
            raw_description="Donation without pillar code",
            explicit_code="",
        )
    ))

    # Edge case 2: Invalid pillar code (should fallback to GC)
    results.append((
        "Invalid pillar code",
        test_edge_case(
            "Invalid pillar code",
            "pay_test_edge_2",
            raw_description="Donation with invalid code",
            explicit_code="INVALID",
        )
    ))

    # Edge case 3: Bracket notation in description
    results.append((
        "Bracket notation in description",
        test_edge_case(
            "Bracket notation in description",
            "pay_test_edge_3",
            raw_description="[GS] Gnanam Series donation",
            explicit_code="",
        )
    ))

    # Edge case 4: Sub-campaign code (GS-25)
    results.append((
        "Sub-campaign code (GS-25)",
        test_edge_case(
            "Sub-campaign code (GS-25)",
            "pay_test_edge_4",
            raw_description="Gnanam Series batch 25",
            explicit_code="GS-25",
        )
    ))

    # Edge case 5: Missing donor name (should default to "Devotee")
    results.append((
        "Missing donor name",
        test_edge_case(
            "Missing donor name",
            "pay_test_edge_5",
            donor_name="",
        )
    ))

    # Edge case 6: Missing donor email (should still process)
    results.append((
        "Missing donor email",
        test_edge_case(
            "Missing donor email",
            "pay_test_edge_6",
            donor_email="",
        )
    ))

    # Edge case 7: Very long description
    long_desc = "This is a very long description that exceeds normal limits " * 10
    results.append((
        "Very long description",
        test_edge_case(
            "Very long description",
            "pay_test_edge_7",
            raw_description=long_desc,
        )
    ))

    # Edge case 8: Special characters in donor note
    results.append((
        "Special characters in donor note",
        test_edge_case(
            "Special characters in donor note",
            "pay_test_edge_8",
            donor_note="Test with special chars: !@#$%^&*()_+-=[]{}|;':\",./<>?",
        )
    ))

    # Edge case 9: Empty donor note
    results.append((
        "Empty donor note",
        test_edge_case(
            "Empty donor note",
            "pay_test_edge_9",
            donor_note="",
        )
    ))

    # Edge case 10: Duplicate payment ID (should be ignored)
    print_test_header("Duplicate payment ID (should be ignored)")
    
    # First attempt - show email
    rules = load_rules()
    rule, campaign_desc = resolve_pillar(rules, "GC", "First attempt")
    subject, body = generate_email_content(
        donor_name="Test Devotee",
        formatted_amount="INR 1,000",
        currency_upper="INR",
        campaign_desc=campaign_desc,
        donor_note="",
        rule=rule
    )
    print(f"EMAIL SUBJECT (First attempt):\n{subject}")
    print(f"\nEMAIL BODY (First attempt):\n{body}")
    print()
    
    result1 = process_donation(
        payment_id="pay_test_duplicate",
        amount_major=1000,
        currency="INR",
        donor_email="test@example.com",
        donor_name="Test Devotee",
        raw_description="First attempt",
        explicit_code="GC",
    )
    print(f"First attempt status: {result1.get('status')}")
    
    # Second attempt (duplicate) - no email shown since it's skipped
    result2 = process_donation(
        payment_id="pay_test_duplicate",
        amount_major=1000,
        currency="INR",
        donor_email="test@example.com",
        donor_name="Test Devotee",
        raw_description="Second attempt (duplicate)",
        explicit_code="GC",
    )
    print(f"Second attempt (duplicate) status: {result2.get('status')} (skipped)")
    results.append(("Duplicate payment ID", result2))

    # Summary
    print("\n" + "="*60)
    print("TEST SUMMARY")
    print("="*60)

    passed = 0
    failed = 0

    for test_name, result in results:
        status = result.get('status')
        if status in ('processed', 'duplicate_ignored'):
            passed += 1
            print(f"✓ {test_name}: {status}")
        else:
            failed += 1
            print(f"✗ {test_name}: {status}")

    print(f"\nTotal: {len(results)} tests")
    print(f"Passed: {passed}")
    print(f"Failed: {failed}")

    # Check generated PDFs
    print("\n" + "="*60)
    print("GENERATED PDFs")
    print("="*60)
    pdf_files = list(RECEIPT_DIR.glob("*.pdf"))
    print(f"Total PDFs generated: {len(pdf_files)}")
    for pdf in sorted(pdf_files)[-5:]:  # Show last 5
        print(f"  - {pdf.name}")

    print("\nTest complete!")
    print("To clean up test data, delete processed.db and receipts/ directory")


if __name__ == "__main__":
    run_all_tests()
