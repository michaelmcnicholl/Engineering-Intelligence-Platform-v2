from datetime import datetime, timezone

from engineering_intelligence.domain.models import Classification, Document, Principal
from engineering_intelligence.security.policy import PolicyEngine


def document(classification: Classification, groups: set[str]) -> Document:
    return Document(
        id="1",
        source="gitlab",
        resource_id="repo:file",
        title="test",
        content="content",
        classification=classification,
        allowed_groups=groups,
        tags=set(),
        revision="1",
        authoritative=True,
        updated_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        content_hash="hash",
    )


def test_group_entitlement_required():
    principal = Principal(
        user_id="michael", groups={"team-a"}, scopes={"context:read"}, model_class="enterprise"
    )
    decision = PolicyEngine().authorise_document(
        principal, document(Classification.CONFIDENTIAL, {"team-b"})
    )
    assert not decision.allowed


def test_external_model_cannot_receive_restricted():
    principal = Principal(
        user_id="michael", groups={"team-a"}, scopes={"context:read"}, model_class="external"
    )
    decision = PolicyEngine().authorise_document(
        principal, document(Classification.RESTRICTED, {"team-a"})
    )
    assert not decision.allowed
