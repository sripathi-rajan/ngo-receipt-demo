# Test Cases & Expected Outputs

## Test Overview
- **Total Tests:** 20 (11 pillars + 9 edge cases)
- **Execution:** `python test_receipts.py`
- **Clean up:** Delete `processed.db` and `receipts/` directory after testing

---

## Test 1-11: All 11 Pillars

### Expected Output Format
For each pillar test, expect:

```
Status: processed
Receipt No: NGO-2027-000001
Pillar Code: <code>
Pillar Name: <pillar_name>
Campaign: <description>
Donor Note: Test donation for <pillar_name>
```

### Pillar Test Cases

| # | Code | Pillar Name | Description | Expected Receipt No |
|---|------|-------------|-------------|---------------------|
| 1 | GC | General Corpus | General donation | NGO-2027-000001 |
| 2 | YS | Yagna Support | Yagna fire ritual for welfare | NGO-2027-000002 |
| 3 | G | Goshalai Support | Goshala A - Cow shelter | NGO-2027-000003 |
| 4 | GS | Gnanam Series Classes Vedic | Vedic education classes | NGO-2027-000004 |
| 5 | ES | Education Support | School education corpus | NGO-2027-000005 |
| 6 | HC | Health Care | Health initiatives fund | NGO-2027-000006 |
| 7 | VS | Vedapatashala Support | Vedapatashala corpus | NGO-2027-000007 |
| 8 | MS | Marriage Support | Traditional wedding aid | NGO-2027-000008 |
| 9 | DW | Destitute Women Empowerment | Shelter and skills training | NGO-2027-000009 |
| 10 | LR | Last Rites Support | Last Rites and Emakriyae | NGO-2027-000010 |
| 11 | DU | Dharma Samashti Upanayanam | Upanayanam ceremony fund | NGO-2027-000011 |

---

## Test 12-20: Edge Cases

### Edge Case 1: No pillar code
**Input:** `explicit_code=""`, `raw_description="Donation without pillar code"`
**Expected:**
```
Status: processed
Pillar Code: GC
Pillar Name: General Corpus
Campaign: Donation without pillar code
```
**Reason:** Fallback to General Corpus when no code provided

---

### Edge Case 2: Invalid pillar code
**Input:** `explicit_code="INVALID"`
**Expected:**
```
Status: processed
Pillar Code: GC
Pillar Name: General Corpus
Campaign: Donation with invalid code
```
**Reason:** Fallback to General Corpus for unrecognized codes

---

### Edge Case 3: Bracket notation in description
**Input:** `raw_description="[GS] Gnanam Series donation"`, `explicit_code=""`
**Expected:**
```
Status: processed
Pillar Code: GS
Pillar Name: Gnanam Series Classes Vedic
Campaign: Gnanam Series donation
```
**Reason:** Extract code from bracket notation `[CODE]` in description

---

### Edge Case 4: Sub-campaign code (GS-25)
**Input:** `explicit_code="GS-25"`
**Expected:**
```
Status: processed
Pillar Code: GS
Pillar Name: Gnanam Series Classes Vedic
Campaign: Gnanam Series batch 25
```
**Reason:** Match base code `GS` from `GS-25` (sub-campaign)

---

### Edge Case 5: Missing donor name
**Input:** `donor_name=""`
**Expected:**
```
Status: processed
Donor Name: Devotee (default)
```
**Reason:** Default to "Devotee" when name is empty

---

### Edge Case 6: Missing donor email
**Input:** `donor_email=""`
**Expected:**
```
Status: processed
```
**Note:** PDF is generated but email is not sent (no recipient)

---

### Edge Case 7: Very long description
**Input:** `raw_description="This is a very long description..."` (repeated 10x)
**Expected:**
```
Status: processed
```
**Note:** Should handle long text without errors, may truncate in PDF

---

### Edge Case 8: Special characters in donor note
**Input:** `donor_note="Test with special chars: !@#$%^&*()_+-=[]{}|;':\",./<>?"`
**Expected:**
```
Status: processed
Donor Note: Test with special chars: !@#$%^&*()_+-=[]{}|;':\",./<>?
```
**Note:** Special characters should be preserved in PDF

---

### Edge Case 9: Empty donor note
**Input:** `donor_note=""`
**Expected:**
```
Status: processed
Donor Note: (empty or not shown in PDF)
```
**Note:** Should handle empty notes gracefully

---

### Edge Case 10: Duplicate payment ID
**Input:** Same `payment_id` sent twice
**Expected:**
```
First attempt: processed
Second attempt (duplicate): duplicate_ignored
```
**Reason:** SQLite deduplication prevents reprocessing

---

## Test Summary Expected Output

```
============================================================================
TEST SUMMARY
============================================================================
✓ Pillar GC: processed
✓ Pillar YS: processed
✓ Pillar G: processed
✓ Pillar GS: processed
✓ Pillar ES: processed
✓ Pillar HC: processed
✓ Pillar VS: processed
✓ Pillar MS: processed
✓ Pillar DW: processed
✓ Pillar LR: processed
✓ Pillar DU: processed
✓ No pillar code: processed
✓ Invalid pillar code: processed
✓ Bracket notation in description: processed
✓ Sub-campaign code (GS-25): processed
✓ Missing donor name: processed
✓ Missing donor email: processed
✓ Very long description: processed
✓ Special characters in donor note: processed
✓ Empty donor note: processed
✓ Duplicate payment ID: duplicate_ignored

Total: 20 tests
Passed: 20
Failed: 0

============================================================================
GENERATED PDFs
============================================================================
Total PDFs generated: 19
  - NGO-2027-000001.pdf
  - NGO-2027-000002.pdf
  - ...
  - NGO-2027-000019.pdf

Test complete!
To clean up test data, delete processed.db and receipts/ directory
```

---

## Running the Tests

```bash
# Run tests
python test_receipts.py

# Clean up after testing
rm -f processed.db
rm -rf receipts/
```

---

## Important Notes

1. **No webhook signature required** - Tests call `process_donation()` directly, bypassing webhook verification
2. **Emails may be sent** - If `GAS_MAIL_URL` is set, test emails will be sent to `test@example.com`
3. **PDFs are generated** - All PDFs are saved to `receipts/` directory
4. **Receipt numbers are sequential** - Each test increments the counter
5. **No changes to original code** - Test script is separate and does not modify `app.py`

---

## Restoring to Original State

After testing, clean up:

```bash
# Delete test database
rm -f processed.db

# Delete generated PDFs
rm -rf receipts/

# Delete test script (optional)
rm test_receipts.py
```

This restores the system to its original state, ready for production use.
