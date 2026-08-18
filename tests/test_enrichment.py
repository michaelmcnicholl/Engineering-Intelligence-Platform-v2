from engineering_intelligence.ingestion.enrichment import adf_to_text, html_to_text


def test_atlassian_content_conversion():
    adf = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "Acceptance criteria"}],
            }
        ],
    }
    assert adf_to_text(adf) == "Acceptance criteria"
    assert html_to_text("<h1>ADR</h1><p>Use idempotency.</p>") == "ADR\nUse idempotency."
