import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI
from pydantic import ValidationError

from .models import Extraction, Groups, Problem, SessionSummary

PROMPTS = Path(__file__).parent / "prompts"


class Usage:
    """Session-scoped provider metrics. Unreported token counts stay null, never invented."""

    def __init__(self, provider, session_id=None):
        self.provider = provider
        self.session_id = session_id
        self.records = []

    def record(self, **row):
        self.records.append(dict(row, provider=self.provider, session_id=self.session_id))

    def totals(self):
        counted = [r for r in self.records if r["total_tokens"] is not None]

        def total(key):
            return sum(r[key] or 0 for r in counted) if counted else None

        stages = {}
        for row in self.records:
            stages[row["stage"]] = stages.get(row["stage"], 0) + 1
        return {
            "provider": self.provider,
            "model": self.records[-1]["model"] if self.records else None,
            "input_tokens": total("input_tokens"),
            "output_tokens": total("output_tokens"),
            "total_tokens": total("total_tokens"),
            "requests": len(self.records),
            "retries": sum(row["retries"] for row in self.records),
            "inference_seconds": round(sum(row["duration_seconds"] for row in self.records), 3),
            "tokens_available": bool(counted),
            "stages": stages,
        }


class Provider:
    def __init__(self, cfg):
        self.cfg = cfg
        self.slots = asyncio.Semaphore(2)

    async def ask(self, model, system, payload, schema, usage=None, stage="inference"):
        if self.slots.locked():
            raise Problem("The local provider queue is busy. Try again shortly.", 429)
        async with self.slots:
            return await self._request(model, system, payload, schema, usage, stage)

    async def _request(self, model, system, payload, schema, usage=None, stage="inference"):
        cfg = self.cfg
        key = cfg.llm_api_key.get_secret_value()
        if not key and not cfg.local_inference:
            raise Problem("Set LLM_API_KEY in the local .env file and restart the backend.", 503)
        shape = schema.model_json_schema()
        fmt = {}
        if cfg.llm_output_mode == "json_object":
            fmt = {"response_format": {"type": "json_object"}}
        elif cfg.llm_output_mode == "json_schema":
            fmt = {
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema.__name__, "schema": shape},
                }
            }
        messages = [
            {"role": "system", "content": system + " Return JSON matching this schema: " + json.dumps(shape)},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)},
        ]
        started = perf_counter()
        tokens = {"input_tokens": None, "output_tokens": None, "total_tokens": None}
        attempts = 0

        def tally(answer):
            # Retry attempts consume tokens too, so every attempt accumulates into one record.
            reported = getattr(answer, "usage", None)
            for key, attr in (
                ("input_tokens", "prompt_tokens"),
                ("output_tokens", "completion_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                value = getattr(reported, attr, None)
                if isinstance(value, int) and not isinstance(value, bool):
                    tokens[key] = (tokens[key] or 0) + value

        def finish(outcome):
            if usage is None:
                return
            usage.record(
                model=model,
                stage=stage,
                outcome=outcome,
                retries=max(attempts - 1, 0),
                duration_seconds=round(perf_counter() - started, 3),
                at=datetime.now(UTC),
                **tokens,
            )

        async with AsyncOpenAI(
            base_url=cfg.llm_base_url, api_key=key or "local", timeout=cfg.llm_timeout_seconds, max_retries=0
        ) as client:
            for attempt in range(cfg.llm_retries + 1):
                try:
                    attempts += 1
                    answer = await client.chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=cfg.llm_temperature,
                        max_tokens=cfg.llm_token_budget,
                        **fmt,
                    )
                    tally(answer)
                    result = schema.model_validate_json(answer.choices[0].message.content or "")
                    finish("succeeded")
                    return result
                except (ValidationError, IndexError, TypeError):
                    if attempt == cfg.llm_retries:
                        finish("invalid_output")
                        raise Problem(
                            "Provider returned invalid structured output. Check the model and token budget.",
                            502,
                        ) from None
                    messages.append(
                        {
                            "role": "user",
                            "content": "The previous response failed schema validation. Return complete valid JSON.",
                        }
                    )
                except APITimeoutError:
                    finish("timed_out")
                    raise Problem("Provider timed out. Retry or increase LLM_TIMEOUT_SECONDS.", 504) from None
                except APIConnectionError:
                    finish("unreachable")
                    raise Problem(
                        "Cannot reach the configured provider. Check the server endpoint.", 503
                    ) from None
                except APIStatusError as exc:
                    print("HTTP STATUS:", exc.status_code, flush=True)
                    print("PROVIDER:", cfg.llm_provider, flush=True)
                    print("BASE URL:", cfg.llm_base_url, flush=True)
                    print("REQUEST URL:", exc.request.url, flush=True)
                    print("MODEL:", repr(model), flush=True)

                    detail = str(exc.body)
                    if key:
                        detail = detail.replace(key, "[REDACTED]")

                    print("PROVIDER ERROR:", detail, flush=True)

                    labels = {
                        401: "Provider authentication failed.",
                        403: "Provider denied access.",
                        404: "Configured model or endpoint is unavailable.",
                        429: "Provider quota or rate limit reached.",
                    }

                    finish("quota_exhausted" if exc.status_code == 429 else "rejected")
                    raise Problem(
                        labels.get(
                            exc.status_code,
                            "Provider rejected the inference request. Check the model and output settings.",
                        ),
                        429 if exc.status_code == 429 else 502,
                    ) from None

    async def template(self, model, name, data, schema, usage=None, stage="inference"):
        return await self.ask(
            model,
            (PROMPTS / (name + ".txt")).read_text(encoding="utf8"),
            data,
            schema,
            usage,
            stage,
        )


def batches(items, budget, weight):
    group = []
    size = 0
    for item in items:
        n = weight(item)
        if group and n + size > budget:
            yield group
            group = []
            size = 0
        group.append(item)
        size += n
    if group:
        yield group


def evidence(candidate, lookup, sources):
    content = candidate.model_dump(exclude={"evidence"})
    refs = []
    for citation in candidate.evidence:
        seg = lookup.get(citation.segment_id)
        if not seg or citation.quote not in seg["text"]:
            content["clarification_notes"].append(
                "A proposed quotation could not be verified against this source chunk."
            )
            continue
        source = sources[seg["source_id"]]
        refs.append(
            dict(
                segment_id=seg["segment_id"],
                source_id=seg["source_id"],
                source_type=source["source_type"],
                filename=source["filename"],
                reference=seg["reference"],
                original_text=citation.quote,
            )
        )
    if not refs:
        content["clarification_notes"].append("No verified source evidence. Check before approval.")
    return content, refs


def combine(target, other):
    for key in ["acceptance_criteria", "clarification_notes"]:
        for value in other[0][key]:
            if value not in target[0][key]:
                target[0][key].append(value)
    for ref in other[1]:
        if ref not in target[1]:
            target[1].append(ref)


async def analyze(provider, model, segments, sources, budget, stage, usage=None):
    rows = []
    summaries = []
    for i, chunk in enumerate(batches(segments, budget, lambda s: len(s["text"]) + 100), 1):
        await stage(f"Analyzing source chunk {i}")
        data = [{k: s[k] for k in ("segment_id", "text")} for s in chunk]
        result = await provider.template(model, "extract", data, Extraction, usage, "extraction")
        summaries.append({"session_title": result.session_title, "summary": result.summary})
        lookup = {s["segment_id"]: s for s in chunk}
        for item in result.requirements:
            row = evidence(item, lookup, sources)
            duplicate = next(
                (
                    known
                    for known in rows
                    if known[0]["description"].casefold() == row[0]["description"].casefold()
                ),
                None,
            )
            if duplicate:
                combine(duplicate, row)
            else:
                rows.append(row)
    await stage("Consolidating requirements")
    # Compare every block pair so equivalent requirements across distant chunks can meet.
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    blocks = list(
        batches(
            range(len(rows)),
            budget // 2,
            lambda i: len(rows[i][0]["description"]) + len(rows[i][0]["title"]) + 50,
        )
    )
    for a, block in enumerate(blocks):
        for b in range(a, len(blocks)):
            ids = block if a == b else block + blocks[b]
            if len(ids) < 2:
                continue
            result = await provider.template(
                model,
                "groups",
                [{"title": rows[i][0]["title"], "description": rows[i][0]["description"]} for i in ids],
                Groups,
                usage,
                "consolidation",
            )
            for group in result.groups:
                if len(group) < 2 or any(i < 0 or i >= len(ids) for i in group):
                    raise Problem("Provider returned invalid consolidation indices.", 502)
                for j in group[1:]:
                    parent[root(ids[j])] = root(ids[group[0]])
            for index, note in result.clarification_notes.items():
                if not index.isdecimal() or int(index) >= len(ids):
                    raise Problem("Provider returned an unknown clarification reference.", 502)
                rows[ids[int(index)]][0]["clarification_notes"].append(note)
    for i, row in enumerate(rows):
        if root(i) != i:
            combine(rows[root(i)], row)
    while len(summaries) > 1:
        # Pairwise reduction guarantees progress even for long partial summaries.
        summaries = [
            (
                await provider.template(
                    model, "summary", summaries[i : i + 2], SessionSummary, usage, "summary"
                )
            ).model_dump()
            if i + 1 < len(summaries)
            else summaries[i]
            for i in range(0, len(summaries), 2)
        ]
    return summaries[0], [row for i, row in enumerate(rows) if root(i) == i]
