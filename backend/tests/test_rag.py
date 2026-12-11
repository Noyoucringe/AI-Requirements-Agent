"""Retrieval, reasoning control and the spending guard. Mocked inference only."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.ai import Provider, Usage, compatible, kind
from backend.app.budget import Budget, exhausted
from backend.app.config import Settings
from backend.app.main import make_app
from backend.app.models import Problem, Summary
from backend.app.prompt_registry import prompt
from backend.app.providers import thinking_mode
from backend.app.rag.chunking import spans
from backend.app.rag.retriever import Corpus, Retriever

from .support import context_for
from .test_workflow import wait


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


@pytest.mark.parametrize("failure", ["retrieval", "similarity"])
def test_analysis_completes_when_rag_step_fails(cfg, monkeypatch, failure):
    calls = []

    async def corpus(self, session):
        return Corpus([], None, self.embedder, 0.0, {
            "mode": "hybrid", "queries": 0, "passages": 0, "context_characters": 0, "latency_ms": 0.0,
        })

    def search(self, *args, **kwargs):
        if failure == "retrieval":
            calls.append("retrieval")
            raise RuntimeError("Search failed")
        return []

    async def similarity(self, texts):
        calls.append("similarity")
        raise RuntimeError("Embedding inference failed")

    original = Provider.template

    async def template(self, target, name, data, schema, *args, **kwargs):
        result = await original(self, target, name, data, schema, *args, **kwargs)
        if name == "extract" and failure == "similarity":
            first = result.requirements[0]
            second = first.model_copy(update={"title": "Return books", "description": "Members return books."})
            return result.model_copy(update={"requirements": [first, second]})
        return result

    monkeypatch.setattr(Retriever, "corpus", corpus)
    monkeypatch.setattr(Corpus, "search", search)
    monkeypatch.setattr(Retriever, "similarity", similarity)
    monkeypatch.setattr(Provider, "template", template)
    with TestClient(make_app(cfg), base_url="http://localhost") as client:
        context = context_for(client)
        response = client.post("/api/analyses", data=dict(context, context="Members renew borrowed books online."))
        response.raise_for_status()
        sid = response.json()["session_id"]
        state = wait(client, sid)
        assert calls == [failure]
        assert state["status"] == "completed", state
        records = client.get("/api/requirements", params={**context, "session_id": sid})
        records.raise_for_status()
        rows = records.json()
        assert len(rows) == (2 if failure == "similarity" else 1)
        assert all(row["evaluation"]["evaluation_status"] == "evaluated" for row in rows)
        if failure == "similarity":
            assert state["usage"]["stages"]["consolidation"] == 1


class RecordingLedger:
    def __init__(self, refuse=False):
        self.refuse, self.held, self.settled = refuse, 0, 0

    async def reserve(self, estimate):
        if self.refuse:
            raise exhausted("No allowance left.")
        self.held += 1
        return estimate

    async def settle(self, held, actual):
        self.settled += 1


def test_the_connectivity_request_is_held_against_the_ledger(cfg, provider_server):
    async def run(ledger, usage):
        provider = Provider(cfg)
        provider.ledger = ledger
        try:
            await provider.reachable(cfg.resolve(), usage)
        finally:
            await provider.close()

    refused = RecordingLedger(refuse=True)
    with pytest.raises(Problem):
        asyncio.run(run(refused, Usage("lmstudio")))
    assert provider_server[1]["requests"] == 0

    ledger, usage = RecordingLedger(), Usage("lmstudio")
    asyncio.run(run(ledger, usage))
    assert (ledger.held, ledger.settled, provider_server[1]["requests"]) == (1, 1, 1)
    [record] = usage.records
    assert (record["stage"], record["outcome"], record["attempts"]) == ("connection_test", "succeeded", 1)
    assert record["cost_usd"] == 0.0


def test_the_connection_test_is_recorded_as_usage(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as client:
        client.post("/api/settings/test").raise_for_status()
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            rows = list(mongo[cfg.mongodb_database].llm_requests.find({"kind": "connection_test"}))
    assert len(rows) == provider_server[1]["requests"] == 2


def test_different_requirement_types_never_merge():
    def stated(value):
        return {"type": kind(value), "actor": "", "behaviours": ["Respond to a search"], "criteria": []}

    assert not compatible(stated("Functional"), stated("Non-functional"))
    assert compatible(stated("Non-functional"), stated("non functional requirement"))
    assert compatible(stated("Functional"), stated(""))


def test_the_extractor_is_asked_for_types_the_merge_guard_tells_apart():
    types = ["Functional", "Non-functional", "Constraint", "Business", "Interface", "Data"]
    assert all(f"{name} (" in prompt("extract") for name in types)
    assert len({kind(name) for name in types}) == len(types)
