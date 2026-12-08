"""Phase 4 provider selection, local inference and reliability.

Every provider interaction here uses the loopback synthetic fixture or a mocked double. No live
credential is read and no provider quota is consumed.
"""

import asyncio
import ssl

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from pymongo import MongoClient

from backend.app.ai import Provider, Usage, classify_status, tls_context
from backend.app.config import Settings
from backend.app.main import make_app
from backend.app.models import Problem, Summary
from backend.app.providers import PROFILES, Target, canonical, restore, validate_model

from .support import context_for
from .test_workflow import wait

CANONICAL = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
    "ollama": "http://127.0.0.1:11434/v1",
}


def groq_as_custom(**extra):
    """The user's working configuration: Groq reached through the legacy custom entry."""
    return Settings(
        _env_file=None,
        llm_provider="custom",
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="openai/gpt-oss-120b",
        llm_api_key=SecretStr("legacy-secret"),
        **extra,
    )


def test_canonical_endpoints_and_profiles():
    for name, url in CANONICAL.items():
        assert PROFILES[name].base_url == url
        assert canonical(url) == name
        assert PROFILES[name].local is url.startswith("http://127.0.0.1")
    assert PROFILES["custom"].base_url == "" and not PROFILES["custom"].discovery


def test_legacy_variables_keep_working():
    cfg = Settings(_env_file=None, llm_provider="gemini", llm_api_key=SecretStr("k"))
    assert cfg.legacy_provider == "gemini" and cfg.configured("gemini")
    target = cfg.resolve()
    assert target.provider == "gemini" and target.model == cfg.llm_model
    assert target.base_url == CANONICAL["gemini"] and not target.local


def test_existing_groq_custom_configuration_is_preserved():
    cfg = groq_as_custom()
    assert cfg.legacy_provider == "groq"
    for name in ("groq", "custom"):
        target = cfg.resolve(name)
        assert target.model == "openai/gpt-oss-120b"
        assert target.base_url == CANONICAL["groq"]
        assert cfg.provider_key(name) == "legacy-secret" and cfg.configured(name)


def test_credentials_are_never_shared_between_providers():
    cfg = groq_as_custom(openai_api_key=SecretStr("openai-secret"))
    assert cfg.provider_key("openai") == "openai-secret"
    for name in ("gemini", "openrouter"):
        assert cfg.provider_key(name) == "" and not cfg.configured(name)
    assert cfg.provider_key("ollama") == "" and cfg.configured("ollama")


def test_local_providers_need_no_credential():
    cfg = Settings(_env_file=None, llm_provider="ollama", llm_base_url="", llm_api_key=SecretStr(""))
    for name in ("lmstudio", "ollama"):
        assert cfg.provider_local(name) and cfg.configured(name)
        assert cfg.resolve(name).local


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/v1",
        "https://user:pass@api.example.com/v1",
        "ftp://127.0.0.1/v1",
        "https://api.example.com/v1?key=secret",
    ],
)
def test_unsafe_endpoints_are_rejected(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_provider="custom", llm_base_url=url, llm_api_key=SecretStr("k"))


def test_loopback_http_is_allowed():
    cfg = Settings(_env_file=None, llm_provider="custom", llm_base_url="http://localhost:1234/v1")
    assert cfg.resolve("custom").local


def test_model_identifiers_are_validated():
    assert validate_model("openai/gpt-oss-120b")
    for bad in ("", " ", "model\nname", "a" * 300):
        with pytest.raises(Problem):
            validate_model(bad)


def test_snapshots_carry_no_credentials_and_survive_settings_changes():
    cfg = groq_as_custom()
    snapshot = cfg.resolve("groq").snapshot()
    assert "legacy-secret" not in str(snapshot)
    assert not [k for k in snapshot if "api_key" in k or "secret" in k or "credential" in k]
    later = Settings(_env_file=None, llm_provider="lmstudio", llm_base_url="", llm_api_key=SecretStr(""))
    rebuilt = later.restore(snapshot)
    assert rebuilt.provider == "groq" and rebuilt.model == "openai/gpt-oss-120b"
    assert rebuilt.base_url == CANONICAL["groq"]


def test_restore_falls_back_for_sessions_without_a_snapshot():
    cfg = Settings(_env_file=None, llm_provider="lmstudio", llm_base_url="")
    fallback = cfg.resolve()
    assert restore({"model": "older-model"}, fallback).model == "older-model"
    assert restore(None, fallback) == fallback


def test_ssl_verification_stays_enabled():
    context = tls_context()
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    cfg = Settings(_env_file=None, llm_provider="lmstudio", llm_base_url="")
    client = Provider(cfg).http()
    try:
        assert isinstance(client, httpx.AsyncClient)
    finally:
        asyncio.run(client.aclose())


def test_settings_expose_providers_without_secrets(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        body = c.get("/api/settings")
        assert body.status_code == 200
        data = body.json()
        assert data["provider"] == "lmstudio" and data["local"] and data["configured"]
        assert {row["provider"] for row in data["providers"]} == set(PROFILES)
        assert all("api_key" not in row for row in data["providers"])
        assert "secret" not in body.text.casefold() and "api_key" not in body.text
        rows = c.get("/api/settings/providers").json()
        assert next(r for r in rows if r["provider"] == "gemini")["configured"] is False


def test_provider_selection_persists_and_switches_without_restart(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        saved = c.put(
            "/api/settings",
            json={
                "provider": "lmstudio",
                "model": "studio-model",
                "beam_size": 4,
                "vad_filter": False,
            },
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["model"] == "studio-model" and saved.json()["beam_size"] == 4
        again = c.put(
            "/api/settings",
            json={"provider": "ollama", "model": "ollama-model", "beam_size": 4, "vad_filter": False},
        )
        assert again.status_code == 200, again.text
        data = again.json()
        assert data["provider"] == "ollama" and data["model"] == "ollama-model"
        # Each provider keeps its own remembered model.
        assert data["models"]["lmstudio"] == "studio-model"
        back = c.put(
            "/api/settings",
            json={"provider": "lmstudio", "model": "studio-model", "beam_size": 4, "vad_filter": False},
        )
        assert back.json()["model"] == "studio-model"
        refused = c.put(
            "/api/settings",
            json={"provider": "openai", "model": "gpt-x", "beam_size": 4, "vad_filter": False},
        )
        assert refused.status_code == 422 and "not configured" in refused.text
        rejected = c.put(
            "/api/settings",
            json={
                "provider": "lmstudio",
                "model": "m",
                "beam_size": 4,
                "vad_filter": False,
                "base_url": "https://evil.example.com/v1",
            },
        )
        assert rejected.status_code == 422


def test_discovery_succeeds_and_degrades_to_manual_entry(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        found = c.get("/api/settings/models").json()
        assert found["models"] == ["model-a", "model-b"]
        assert found["reachable"] and found["source"] == "discovery"
        provider_server[1]["models_code"] = 500
        failed = c.get("/api/settings/models").json()
        assert failed["models"] == [] and failed["source"] == "manual" and failed["detail"]
        missing = c.get("/api/settings/models", params={"name": "openai"}).json()
        assert missing["source"] == "manual" and not missing["reachable"]
        assert c.get("/api/settings/models", params={"name": "nonsense"}).status_code == 422


def test_connection_test_separates_connectivity_from_structured_output(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        ok = c.post("/api/settings/test", json={"provider": "lmstudio", "model": "test-model"}).json()
        assert ok["connectivity"] == "ok" and ok["structured_output"] == "ok"
        assert ok["provider"] == "lmstudio" and ok["local"]
        provider_server[1]["bad"] = 10
        partial = c.post("/api/settings/test").json()
        assert partial["connectivity"] == "ok" and partial["structured_output"] == "unsupported"
        assert partial["detail"] and "api_key" not in partial["detail"]


def test_sessions_record_an_immutable_provider_snapshot(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        sid = c.post("/api/analyses", data={**context_for(c), "context": "Members must renew books."}).json()[
            "session_id"
        ]
        info = wait(c, sid)
        assert info["status"] == "completed", info
        configuration = info["configuration"]
        assert configuration["provider"] == "lmstudio" and configuration["model"] == "test-model"
        assert configuration["base_url"] == provider_server[0] and configuration["local"]
        assert info["usage"]["provider"] == "lmstudio" and info["usage"]["model"] == "test-model"
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        stored = mongo[cfg.mongodb_database].analysis_sessions.find_one({"session_id": sid})
        assert "api_key" not in str(stored) and "legacy-secret" not in str(stored)
        rows = list(mongo[cfg.mongodb_database].llm_requests.find({"session_id": sid}))
        assert rows and {r["provider"] for r in rows} == {"lmstudio"}
        assert not {"api_key", "authorization", "prompt", "messages"} & set(rows[0])


def test_queued_analyses_keep_their_own_provider(cfg, provider_server):
    """A settings change after submission must not retarget work already in the queue."""
    snapshot = cfg.resolve().snapshot()
    switched = Settings(
        _env_file=None,
        mongodb_database=cfg.mongodb_database,
        llm_provider="ollama",
        llm_base_url="",
        llm_model="other-model",
    )
    kept = switched.restore(snapshot)
    assert kept.provider == "lmstudio" and kept.base_url == snapshot["base_url"]
    assert kept.model == "test-model"


def test_evaluation_coverage_reflects_current_records(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        sid = c.post("/api/analyses", data={**context_for(c), "context": "Members must renew books."}).json()[
            "session_id"
        ]
        assert wait(c, sid)["status"] == "completed"
        item = c.get("/api/analyses/" + sid).json()
        assert item["evaluated_count"] == 1 and item["unevaluated_count"] == 0
        rid = c.get("/api/requirements", params={"session_id": sid}).json()[0]["requirement_id"]
        assert c.delete("/api/requirements/" + rid).status_code == 200
        after = c.get("/api/analyses/" + sid).json()
        assert after["evaluated_count"] == 0 and after["unevaluated_count"] == 0
        listed = next(row for row in c.get("/api/analyses").json() if row["session_id"] == sid)
        assert listed["evaluated_count"] == 0


def test_transient_failures_retry_within_their_budget(cfg, provider_server):
    provider_server[1]["transient"] = 2
    provider = Provider(cfg)
    usage = Usage("lmstudio", "retry")
    target = cfg.resolve()
    assert asyncio.run(provider.ask(target, "test", {}, Summary, usage)).summary
    asyncio.run(provider.close())
    totals = usage.totals()
    assert totals["retries"] >= 2 and totals["attempts"] >= 3 and totals["operations"] == 1

    provider_server[1]["transient"] = 50
    exhausted = Provider(cfg)
    with pytest.raises(Problem):
        asyncio.run(exhausted.ask(cfg.resolve(), "test", {}, Summary))
    asyncio.run(exhausted.close())


def test_quota_and_rate_limits_are_classified_separately():
    class Status(Exception):
        def __init__(self, code, text):
            self.status_code = code
            self.response = httpx.Response(code, text=text)
            self.body = text

    quota = classify_status(Status(429, "You exceeded your current quota"))
    assert quota.category == "quota_exhausted" and not quota.retryable
    limited = classify_status(Status(429, "Too many requests"))
    assert limited.category == "rate_limited" and limited.retryable
    for code, category in ((401, "authentication"), (403, "permission"), (500, "provider_error")):
        assert classify_status(Status(code, "")).category == category
    assert not classify_status(Status(401, "")).retryable
    context = classify_status(Status(400, "This model's maximum context length is 8192 tokens"))
    assert context.category == "context_length_exceeded"


def test_oversized_requests_split_within_a_bounded_depth(cfg, provider_server):
    """A context-length rejection splits the request instead of failing the analysis."""
    from backend.app.ai import halves, headroom

    target = cfg.resolve()
    assert target.split_depth == cfg.llm_split_depth
    chunk = [{"segment_id": f"s.{i}", "text": "renew " * 50} for i in range(4)]
    left, right = halves(chunk)
    assert len(left) == 2 and len(right) == 2
    lone = [{"segment_id": "s.1", "text": "renew " * 500}]
    first, second = halves(lone)
    assert first[0]["segment_id"] == second[0]["segment_id"] == "s.1"
    assert headroom("extract", Summary, target.token_budget) < target.token_budget


def test_partial_token_reporting_is_explicit(cfg, provider_server):
    provider_server[1]["usage"] = False
    usage = Usage("lmstudio", "partial")
    provider = Provider(cfg)
    target = cfg.resolve()
    assert asyncio.run(provider.ask(target, "test", {}, Summary, usage)).summary
    totals = usage.totals()
    assert totals["token_coverage"] == "unavailable" and not totals["tokens_available"]
    assert totals["total_tokens"] is None and not totals["tokens_complete"]
    provider_server[1]["usage"] = True
    assert asyncio.run(provider.ask(target, "test", {}, Summary, usage)).summary
    asyncio.run(provider.close())
    mixed = usage.totals()
    assert mixed["token_coverage"] == "partial" and not mixed["tokens_complete"]
    assert mixed["tokens_available"] and mixed["total_tokens"] == 18


def test_target_is_immutable():
    cfg = Settings(_env_file=None, llm_provider="lmstudio", llm_base_url="")
    target = cfg.resolve()
    assert isinstance(target, Target)
    with pytest.raises(Exception):
        target.model = "other"
    assert target.using(model="other").model == "other" and target.model != "other"


def test_evaluation_deadline_keeps_finished_batches(cfg):
    """An evaluation deadline must not discard scores that were already produced."""
    from backend.app.evaluation import assess, unavailable
    from backend.app.models import Assessment, Assessments

    from .support import BASE

    rows = [
        (
            dict(BASE, title=f"Requirement {i}", description="Members renew borrowed books. " * 80),
            [{"segment_id": "s.1", "original_text": "renew"}],
        )
        for i in range(2)
    ]

    class Slow:
        def __init__(self):
            self.calls = 0

        async def template(self, target, name, data, schema, usage=None, stage="inference"):
            self.calls += 1
            if self.calls > 1:
                await asyncio.sleep(10)
            return Assessments(
                assessments=[
                    Assessment(
                        index=item["index"],
                        components={
                            "source_grounding": 40,
                            "semantic_faithfulness": 30,
                            "specificity": 20,
                            "assumption_independence": 10,
                        },
                        alignment_reason="The cited segment states this obligation.",
                    )
                    for item in data
                ]
            )

    async def run():
        results = [None, None]
        # Long requirements force one batch each, so the deadline lands between batches.
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.4):
                await assess(Slow(), cfg.resolve(), rows, {"s.1": {"text": "renew"}}, 2000, results=results)
        return results

    results = asyncio.run(run())
    assert results[0] and results[0]["evaluation_status"] == "evaluated"
    assert results[1] is None
    filled = unavailable(1, "unavailable", "Evaluation exceeded its time limit.")
    assert filled["alignment_score"] is None and filled["evaluation_status"] == "unavailable"


# Phase 4 review corrections ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["groq", "openai", "openrouter", "lmstudio", "ollama"])
def test_named_provider_never_inherits_the_default_gemini_endpoint(name):
    cfg = Settings(_env_file=None, llm_provider=name, llm_api_key=SecretStr("k"))
    assert cfg.provider_base_url(name) == CANONICAL[name]
    assert cfg.resolve(name).base_url == CANONICAL[name]
    assert cfg.legacy_provider == name


def test_custom_without_an_explicit_endpoint_is_not_configured():
    cfg = Settings(_env_file=None, llm_provider="custom", llm_api_key=SecretStr("k"))
    assert cfg.legacy_provider == "custom"
    assert cfg.provider_base_url("custom") == "" and not cfg.configured("custom")
    # The key configures custom only; Gemini must not receive it.
    assert cfg.provider_key("gemini") == ""


def test_named_provider_cannot_point_at_another_providers_endpoint():
    with pytest.raises(ValidationError, match="endpoint"):
        Settings(
            _env_file=None,
            llm_provider="gemini",
            llm_base_url=CANONICAL["groq"],
            llm_api_key=SecretStr("gemini-secret"),
        )
    with pytest.raises(ValidationError, match="endpoint"):
        Settings(_env_file=None, openai_base_url=CANONICAL["openrouter"])


def test_authorized_server_side_override_is_preserved():
    cfg = Settings(
        _env_file=None,
        llm_provider="lmstudio",
        llm_base_url="",
        openai_base_url="https://gateway.internal.example/v1",
        openai_api_key=SecretStr("openai-secret"),
    )
    assert cfg.resolve("openai").base_url == "https://gateway.internal.example/v1"


@pytest.mark.parametrize("field", ["lmstudio_base_url", "ollama_base_url"])
def test_local_providers_stay_on_loopback(field):
    with pytest.raises(ValidationError, match="loopback"):
        Settings(_env_file=None, **{field: "https://models.example.com/v1"})


def test_groq_custom_configuration_still_shares_only_its_own_key():
    cfg = groq_as_custom()
    assert cfg.provider_base_url("custom") == CANONICAL["groq"]
    assert cfg.provider_key("gemini") == "" and cfg.provider_base_url("gemini") == CANONICAL["gemini"]


def test_evaluation_allowance_never_exceeds_the_remaining_deadline():
    from backend.app.jobs import evaluation_allowance

    cfg = Settings(
        _env_file=None,
        llm_provider="lmstudio",
        analysis_timeout_seconds=600,
        persistence_reserve_seconds=60,
        evaluation_timeout_seconds=900,
    )
    assert evaluation_allowance(cfg, 0) == 540
    assert evaluation_allowance(cfg, 530) == 10
    # Extraction finished close to the deadline: no unsafe minimum, evaluation is skipped.
    assert evaluation_allowance(cfg, 539.5) is None
    assert evaluation_allowance(cfg, 700) is None


def test_extraction_near_the_deadline_keeps_requirements(provider_server):
    from uuid import uuid4

    name = "requirements_studio_test_" + uuid4().hex
    cfg = Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_server[0],
        # The reserve consumes the whole window, so no evaluation time remains.
        analysis_timeout_seconds=30,
        persistence_reserve_seconds=30,
        auth_required=False,
    )
    try:
        with TestClient(make_app(cfg), base_url="http://localhost") as c:
            sid = c.post(
                "/api/analyses", data={**context_for(c), "context": "Members must renew books."}
            ).json()["session_id"]
            info = wait(c, sid)
            assert info["status"] == "completed", info
            assert "skipped" in info["evaluation_error"]
            rows = c.get("/api/requirements", params={"session_id": sid}).json()
            assert rows and rows[0]["evaluation"]["evaluation_status"] == "unavailable"
            assert rows[0]["evaluation"]["alignment_score"] is None
            assert info["usage"]["stages"].get("evaluation") is None
    finally:
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)


def test_partially_reported_token_fields_are_not_complete():
    usage = Usage("lmstudio", "fields")
    usage.record(
        model="m",
        stage="extraction",
        outcome="succeeded",
        duration_seconds=0.1,
        input_tokens=11,
        output_tokens=None,
        total_tokens=None,
        tokens_reported=0,
        tokens_missing=["output_tokens", "total_tokens"],
    )
    totals = usage.totals()
    assert totals["token_coverage"] == "partial" and not totals["tokens_complete"]
    assert totals["input_tokens"] == 11
    assert totals["output_tokens"] is None and totals["total_tokens"] is None
    assert totals["token_fields"] == {
        "input_tokens": "partial",
        "output_tokens": "unavailable",
        "total_tokens": "unavailable",
    }


def test_provider_reporting_only_some_fields_is_partial(cfg, provider_server):
    provider_server[1]["usage"] = "partial"
    usage = Usage("lmstudio", "fields")
    provider = Provider(cfg)
    assert asyncio.run(provider.ask(cfg.resolve(), "test", {}, Summary, usage)).summary
    asyncio.run(provider.close())
    totals = usage.totals()
    assert totals["token_coverage"] == "partial" and not totals["tokens_complete"]
    assert totals["input_tokens"] == 11 and totals["total_tokens"] is None


def test_legacy_and_partially_accumulated_usage_remain_partial():
    usage = Usage("groq")
    usage.record(
        model="m",
        stage="extraction",
        outcome="succeeded",
        duration_seconds=1,
        input_tokens=12,
        output_tokens=5,
        total_tokens=17,
    )
    assert usage.totals()["token_coverage"] == "partial"
    usage.records[0].update(attempts=2, tokens_reported=1, tokens_missing=["input_tokens"])
    assert usage.totals()["token_fields"]["input_tokens"] == "partial"
