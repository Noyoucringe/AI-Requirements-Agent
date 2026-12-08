import asyncio

import pytest

from backend.app.ai import Provider, analyze, evidence
from backend.app.config import Settings
from backend.app.models import Candidate, Extraction, Groups, Problem, Summary

from .support import CANDIDATE


def test_unverified_evidence():
    item = Candidate(**CANDIDATE, evidence=[{"segment_id": "unknown", "quote": "Unsupported"}])
    content, refs = evidence(item, {}, {})
    assert not refs and content["clarification_notes"]


def test_cross_chunk_merge(cfg):
    segments = [
        {
            "segment_id": str(i),
            "source_id": "s",
            "reference": {"paragraph": i + 1},
            "text": ("renew " + str(i)) * 200,
        }
        for i in range(3)
    ]

    class SemanticTestProvider:
        async def template(self, model, name, data, schema, usage=None, stage="inference"):
            if name == "extract":
                first = data[0]
                return Extraction(
                    session_title="Library Renewals",
                    summary="A renewal.",
                    requirements=[
                        Candidate(
                            **dict(CANDIDATE, description="Renew books " + first["segment_id"]),
                            evidence=[{"segment_id": first["segment_id"], "quote": "renew"}],
                        )
                    ],
                )
            if name == "groups":
                return Groups(groups=[list(range(len(data)))], clarification_notes={"0": "Clarify renewals."})
            return schema(session_title="Library Management System", summary="Renewals across sources.")

    async def stage(_):
        pass

    summary, rows = asyncio.run(
        analyze(
            SemanticTestProvider(),
            cfg.resolve(),
            segments,
            {"s": {"source_type": "text", "filename": "brief"}},
            1900,
            stage,
        )
    )
    assert len(rows) == 1 and len(rows[0][1]) == 3
    assert rows[0][0]["clarification_notes"] and summary


def test_malformed_retries(cfg, provider_server):
    provider_server[1]["bad"] = 2
    p = Provider(cfg)
    target = cfg.resolve()
    assert asyncio.run(p.ask(target, "test", {}, Summary)).summary
    assert provider_server[1]["requests"] == 3
    provider_server[1]["bad"] = 10
    with pytest.raises(Problem, match="invalid structured output"):
        asyncio.run(p.ask(target, "test", {}, Summary))
    assert provider_server[1]["requests"] == 6


@pytest.mark.parametrize(
    "code,message", [(401, "authentication"), (404, "unavailable"), (429, "rate limit")]
)
def test_provider_failure(cfg, provider_server, code, message):
    provider_server[1]["code"] = code
    with pytest.raises(Problem, match=message):
        asyncio.run(Provider(cfg).ask(cfg.resolve(), "test", {}, Summary))


@pytest.mark.live
def test_private_provider():
    cfg = Settings()
    if not cfg.llm_api_key.get_secret_value() and not cfg.local_inference:
        pytest.skip("No private LLM_API_KEY configured")
    out = asyncio.run(
        Provider(cfg).template(
            cfg.resolve(),
            "extract",
            [{"segment_id": "demo.1", "text": "Library members must renew borrowed books online."}],
            Extraction,
        )
    )
    assert out.requirements and any(c.segment_id == "demo.1" for r in out.requirements for c in r.evidence)
