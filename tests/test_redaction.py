from engineering_intelligence.security.redaction import Redactor


def test_redacts_secret_email_and_card():
    text = "api_key=abcdefghijklmnop user=michael@example.com card=4111 1111 1111 1111"
    output, findings = Redactor().redact(text)
    categories = {finding.category for finding in findings}
    assert "abcdefghijklmnop" not in output
    assert "michael@example.com" not in output
    assert "4111 1111 1111 1111" not in output
    assert {"GENERIC_SECRET", "EMAIL", "PAYMENT_CARD"}.issubset(categories)
