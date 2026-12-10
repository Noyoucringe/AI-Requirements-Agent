"""Retrieval, reasoning control and the spending guard. Mocked inference only."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.ai import Provider, Usage, compatible
from backend.app.budget import Budget
from backend.app.config import Settings
from backend.app.main import make_app
from backend.app.models import Problem, Summary
from backend.app.providers import thinking_mode
from backend.app.rag.chunking import spans

from .support import context_for


def test_long_segments_are_fully_covered():
    text = "The system locks the account after five attempts. " * 60
    found = spans(text, 200)
    assert found[0][0] == 0 and found[-1][1] == len(text)
    assert all(a[1] == b[0] and a[1] - a[0] <= 200 for a, b in zip(found, found[1:]))


def test_thinking_is_sent_only_to_deepseek():
    def target(url, **extra):
        return Settings(_env_file=None, llm_provider="custom", llm_base_url=url, llm_model="deepseek-flash",
                        **extra).resolve()

    assert thinking_mode(target("https://api.deepseek.com"), "evaluation") == "disabled"
    assert thinking_mode(target("https://api.deepseek.com", llm_thinking_stages="rewrite"), "rewrite") == "enabled"
    assert thinking_mode(target("https://example.com/v1"), "evaluation") is None


def test_budget_refuses_before_sending(cfg, provider_server):
    provider = Provider(cfg)
    usage = Usage("lmstudio", "budget")
    usage.budget = Budget(max_requests=1)

    async def run():
        target = cfg.resolve()
        await provider.ask(target, "test", {}, Summary, usage)
        with pytest.raises(Problem) as refused:
            await provider.ask(target, "test", {}, Summary, usage)
        await provider.close()
        return refused.value

    assert asyncio.run(run()).category == "budget_exhausted"
    assert provider_server[1]["requests"] == 1 and usage.totals()["budget_exhausted"]


def test_incompatible_obligations_never_merge():
    base = {"actor": "user", "behaviours": ["Lock after 5 attempts"], "criteria": []}
    assert compatible(base, dict(base))
    assert not compatible(base, dict(base, actor="administrator"))
    assert not compatible(base, dict(base, behaviours=["Lock after 3 attempts"]))
    assert not compatible(base, dict(base, behaviours=["Never lock after 5 attempts"]))


def test_embeddings_are_scoped_to_their_analysis_and_deleted_with_it(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as client:
        context = context_for(client)
        ids = []
        for text in ("Members renew borrowed books online.", "Staff renew a parking permit yearly."):
            session = client.post("/api/analyses", data=dict(context, context=text))
            sid = session.json()["session_id"]
            for _ in range(200):
                state = client.get("/api/analyses/" + sid, params={"project_id": context["project_id"]}).json()
                if state["status"] in {"completed", "failed"}:
                    break
                asyncio.run(asyncio.sleep(0.1))
            assert state["status"] == "completed", state
            ids.append(sid)
        if state["usage"]["retrieval"]["mode"] != "hybrid":
            pytest.skip("The local embedding model is not installed.")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            stored = mongo[cfg.mongodb_database].source_embeddings
            assert {row["session_id"] for row in stored.find()} == set(ids)
            assert all(row["project_id"] == context["project_id"] for row in stored.find())
            client.delete("/api/analyses/" + ids[0], params={"project_id": context["project_id"]})
            assert {row["session_id"] for row in stored.find()} == {ids[1]}
