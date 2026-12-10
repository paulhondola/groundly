import pytest
from groundly_contracts.rag import RagHit, RagSearchRequest
from pydantic import ValidationError


def test_rag_dtos_refuse_unknown_fields_and_out_of_range_k():
    with pytest.raises(ValidationError):
        RagHit(
            source="s",
            relative_path="a.pdf",
            page=1,
            heading_path=None,
            text="t",
            score=1.0,
            extra=1,
        )
    with pytest.raises(ValidationError):
        RagSearchRequest(subject="s", query="q", k=0)
