import asyncio
import json
import logging
import random
import ssl
from datetime import UTC, datetime
from functools import cache
from time import perf_counter

import httpx
import truststore
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI
from pydantic import ValidationError

from .models import Extraction, Groups, Problem, SessionSummary
from .prompt_registry import REGISTRY, content_hash, prompt
from .requirement_template import add_note, harmonize, keep_sources, merge

log = logging.getLogger("requirements_studio.provider")

# Categories a larger request can recover from by splitting rather than retrying.
OVERSIZED = {"context_length_exceeded", "output_truncated"}
# Transient categories worth a bounded retry. Exhausted quotas, bad credentials and missing
# models are never retried.
TRANSIENT = {"rate_limited", "provider_error", "connection_timeout", "unreachable", "local_unavailable"}

QUOTA_TERMS = ("quota", "billing", "insufficient", "credit", "exceeded your current", "daily limit")
CONTEXT_TERMS = (
    "context length",
    "context_length",
    "maximum context",
    "too many tokens",
    "reduce the length",
    "input is too long",
    "token limit",
    "larger than the maximum",
)
MODEL_TERMS = ("model", "deployment")


def tls_context():
    """System trust store, so authorized corporate HTTPS inspection works without disabling TLS."""
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def serialized(value):
    return len(json.dumps(value, ensure_ascii=False, default=str))


def tight(value):
    return json.dumps(value, separators=(",", ":"))


def provider_schema(model):
    """The JSON Schema sent to a provider, without annotations that constrain nothing.

    Titles, docstrings and defaults would be repeated in every request and spend the budget that
    belongs to source text. Property names are kept even when they read like annotations.
    """

    def strip(node, names=False):
        if isinstance(node, dict):
            return {
                key: strip(value, key in ("properties", "$defs"))
                for key, value in node.items()
                if names or key not in ("title", "description", "default")
            }
        return [strip(value) for value in node] if isinstance(node, list) else node

    return strip(model.model_json_schema())


def estimate_tokens(characters):
    """Conservative estimate of about three characters per token.

    Real tokenization is not available for every provider, so values derived from this are
    reported and documented as estimates, never as measured counts.
    """
    return characters // 3 + 1


class Issue:
    """A classified provider failure. Bodies are inspected to classify, never logged."""

    def __init__(self, category, message, code, retryable=False, retry_after=None):
        self.category = category
        self.message = message
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after

    def problem(self):
        return Problem(self.message, self.code, self.category)


def _body(exc):
    try:
        return json.dumps(getattr(exc, "body", None), default=str).casefold()
    except Exception:
        return ""


def _retry_after(exc):
    try:
        value = float(exc.response.headers.get("retry-after", ""))
    except (AttributeError, TypeError, ValueError):
        return None
    return value if 0 <= value <= 3600 else None


def classify_status(exc):
    text = _body(exc)
    code = getattr(exc, "status_code", 0)
    if code == 401:
        return Issue("authentication", "Provider authentication failed. Check this provider's API key.", 502)
    if code == 403:
        return Issue("permission", "Provider denied access to this model or endpoint.", 502)
    if code == 404:
        if any(term in text for term in MODEL_TERMS):
            return Issue("model_not_found", "The selected model is unavailable for this provider.", 502)
        return Issue("endpoint_unavailable", "The provider endpoint is unavailable. Check its base URL.", 502)
    if code == 429:
        if any(term in text for term in QUOTA_TERMS):
            return Issue(
                "quota_exhausted", "Provider quota is exhausted. Check the account plan or billing.", 429
            )
        return Issue(
            "rate_limited", "Provider rate limit reached. Try again shortly.", 429, True, _retry_after(exc)
        )
    if code in {400, 413, 422} and any(term in text for term in CONTEXT_TERMS):
        return Issue("context_length_exceeded", "The request exceeded the model's context length.", 413)
    if code >= 500:
        return Issue("provider_error", "The provider reported a server error.", 502, True, _retry_after(exc))
    return Issue(
        "rejected", "Provider rejected the inference request. Check the model and output settings.", 502
    )


def classify_connection(exc, local):
    cause, chain = exc.__cause__, []
    while cause is not None and len(chain) < 8:
        chain.append(cause)
        cause = cause.__cause__
    if any(isinstance(item, ssl.SSLError) for item in chain) or any(
        "certificate" in str(item).casefold() for item in chain
    ):
        return Issue(
            "ssl_verification",
            "TLS certificate verification failed. Install the inspection certificate in the Windows "
            "trust store; verification is never disabled.",
            502,
        )
    if local:
        return Issue(
            "local_unavailable",
            "The local inference server is not responding at its configured address.",
            503,
            True,
        )
    return Issue("unreachable", "Cannot reach the configured provider endpoint.", 503, True)


class Usage:
    """Session-scoped provider metrics.

    Logical operations, real API attempts and retries are counted separately, and partially
    reported token totals are never presented as complete totals.
    """

    def __init__(self, provider, session_id=None):
        self.provider = provider
        self.session_id = session_id
        self.records = []

    def record(self, **row):
        row.setdefault("attempts", 1)
        row.setdefault("tokens_reported", 0)
        self.records.append(
            dict(row, provider=row.get("provider") or self.provider, session_id=self.session_id)
        )

    def totals(self):
        records = self.records
        attempts = sum(r.get("attempts", 1) for r in records)
        reported = sum(r.get("tokens_reported", 0) for r in records)
        keys = ("input_tokens", "output_tokens", "total_tokens")
        counted = [r for r in records if any(r.get(k) is not None for k in keys)]

        def total(key):
            # A field nobody reported stays unavailable rather than becoming zero.
            values = [r[key] for r in records if r.get(key) is not None]
            return sum(values) if values else None

        def field(key):
            have = sum(
                1 for r in records if r.get(key) is not None and key not in r.get("tokens_missing", ())
            )
            if not any(r.get(key) is not None for r in records):
                return "unavailable"
            return "complete" if have == len(records) and reported >= attempts else "partial"

        stages, failures = {}, {}
        for row in records:
            stages[row["stage"]] = stages.get(row["stage"], 0) + 1
            if row["outcome"] != "succeeded":
                failures[row["outcome"]] = failures.get(row["outcome"], 0) + 1
        coverage = (
            "unavailable"
            if not counted
            else ("complete" if all(field(k) == "complete" for k in keys) else "partial")
        )
        return {
            "provider": records[-1].get("provider") if records else self.provider,
            "model": records[-1]["model"] if records else None,
            "input_tokens": total("input_tokens"),
            "output_tokens": total("output_tokens"),
            "total_tokens": total("total_tokens"),
            "operations": len(records),
            "attempts": attempts,
            "attempts_with_tokens": reported,
            "requests": len(records),
            "retries": sum(r.get("retries", 0) for r in records),
            "inference_seconds": round(sum(r["duration_seconds"] for r in records), 3),
            "tokens_available": bool(counted),
            "tokens_complete": coverage == "complete",
            "token_coverage": coverage,
            "token_fields": {key: field(key) for key in keys},
            "stages": stages,
            "failures": failures,
        }


class Provider:
    """One shared verified-TLS HTTP client serving inference, discovery and connection tests."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.slots = asyncio.Semaphore(2)
        self._http = None

    def http(self):
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                verify=tls_context(), timeout=httpx.Timeout(self.cfg.llm_timeout_seconds)
            )
        return self._http

    async def close(self):
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._http = None

    def client(self, target, timeout=None):
        key = self.cfg.provider_key(target.provider)
        if not key and not target.local:
            raise Problem(
                f"Set {target.provider.upper()}_API_KEY or LLM_API_KEY in the local .env file "
                "and restart the backend.",
                503,
                "not_configured",
            )
        return AsyncOpenAI(
            http_client=self.http(),
            base_url=target.base_url,
            api_key=key or "local",
            timeout=timeout or target.timeout_seconds,
            max_retries=0,
        )

    def _fail(self, issue, target, stage, attempt):
        log.warning(
            "provider request failed provider=%s model=%s stage=%s status=%s category=%s attempt=%s",
            target.provider,
            target.model,
            stage,
            issue.code,
            issue.category,
            attempt,
        )
        return issue

    async def models(self, target):
        """Model discovery. Callers fall back to manual entry when a provider does not support it."""
        try:
            page = await self.client(target, self.cfg.discovery_timeout_seconds).models.list()
        except APITimeoutError:
            raise Problem("Model discovery timed out for this provider.", 504, "connection_timeout") from None
        except APIConnectionError as exc:
            raise classify_connection(exc, target.local).problem() from None
        except APIStatusError as exc:
            raise classify_status(exc).problem() from None
        return sorted({item.id for item in getattr(page, "data", None) or [] if getattr(item, "id", "")})

    async def reachable(self, target):
        """Plain connectivity only. Structured-output compatibility is checked separately."""
        client = self.client(target, self.cfg.discovery_timeout_seconds)
        try:
            await client.chat.completions.create(
                model=target.model,
                messages=[{"role": "user", "content": "Reply with the word ready."}],
                max_tokens=16,
                temperature=0,
            )
        except APITimeoutError:
            raise Problem("The provider did not respond in time.", 504, "connection_timeout") from None
        except APIConnectionError as exc:
            raise classify_connection(exc, target.local).problem() from None
        except APIStatusError as exc:
            raise classify_status(exc).problem() from None
        return True

    async def ask(self, target, system, payload, schema, usage=None, stage="inference", prompt_id=None):
        if self.slots.locked():
            raise Problem("The local provider queue is busy. Try again shortly.", 429, "busy")
        async with self.slots:
            return await self._request(target, system, payload, schema, usage, stage, prompt_id)

    async def _request(self, target, system, payload, schema, usage=None, stage="inference", prompt_id=None):
        client = self.client(target)
        shape = provider_schema(schema)
        fmt = {}
        if target.output_mode == "json_object":
            fmt = {"response_format": {"type": "json_object"}}
        elif target.output_mode == "json_schema":
            fmt = {
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema.__name__, "schema": shape},
                }
            }
        instruction = (
            " Return JSON matching the supplied response schema."
            if target.output_mode == "json_schema"
            else " Return JSON matching this schema: " + tight(shape)
        )
        messages = [
            {"role": "system", "content": system + instruction},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, default=str)},
        ]
        started = perf_counter()
        tokens = {"input_tokens": None, "output_tokens": None, "total_tokens": None}
        state = {
            "attempts": 0,
            "schema": 0,
            "transient": 0,
            "reported": 0,
            "waited": 0.0,
            "missing": set(),
        }

        def tally(answer):
            # Every attempt consumes tokens, including schema-validation retries.
            reported = getattr(answer, "usage", None)
            seen = 0
            for key, attr in (
                ("input_tokens", "prompt_tokens"),
                ("output_tokens", "completion_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                value = getattr(reported, attr, None)
                if isinstance(value, int) and not isinstance(value, bool):
                    tokens[key] = (tokens[key] or 0) + value
                    seen += 1
                else:
                    state["missing"].add(key)
            # Only an attempt reporting every field counts as fully reported.
            state["reported"] += 1 if seen == 3 else 0

        def finish(outcome):
            if usage is None:
                return
            trace = {}
            if prompt_id:
                trace = dict(
                    prompt_id=prompt_id, prompt_version=REGISTRY[prompt_id].version,
                    prompt_hash=content_hash(prompt_id), output_schema=schema.__name__,
                    output_mode=target.output_mode, temperature=target.temperature,
                    max_output_tokens=target.token_budget, validation_failures=state["schema"],
                )
            usage.record(
                provider=target.provider,
                model=target.model,
                stage=stage,
                outcome=outcome,
                attempts=state["attempts"],
                tokens_reported=state["reported"],
                tokens_missing=sorted(state["missing"]),
                retries=max(state["attempts"] - 1, 0),
                duration_seconds=round(perf_counter() - started, 3),
                at=datetime.now(UTC),
                **trace,
                **tokens,
            )

        async def hold(issue):
            """Bounded exponential backoff with jitter, honoring a usable Retry-After."""
            remaining = target.retry_budget_seconds - state["waited"]
            if issue.retry_after is not None:
                delay = issue.retry_after
            else:
                capped = min(target.retry_base_seconds * 2 ** state["transient"], target.retry_max_seconds)
                delay = capped * (0.5 + random.random() / 2)
            if delay > remaining:
                return False
            state["waited"] += delay
            await asyncio.sleep(delay)
            return True

        async def give_up(issue):
            self._fail(issue, target, stage, state["attempts"])
            state["transient"] += 1
            if issue.retryable and state["transient"] <= target.transient_retries and await hold(issue):
                return False
            finish(issue.category)
            return True

        while True:
            state["attempts"] += 1
            try:
                answer = await client.chat.completions.create(
                    model=target.model,
                    messages=messages,
                    temperature=target.temperature,
                    max_tokens=target.token_budget,
                    **fmt,
                )
                tally(answer)
                choice = answer.choices[0]
                if getattr(choice, "finish_reason", None) == "length":
                    issue = Issue(
                        "output_truncated",
                        "The provider truncated its structured output. The request was too large.",
                        413,
                    )
                    self._fail(issue, target, stage, state["attempts"])
                    finish(issue.category)
                    raise issue.problem()
                result = schema.model_validate_json(choice.message.content or "")
                finish("succeeded")
                return result
            except asyncio.CancelledError:
                finish("cancelled")
                raise
            except (ValidationError, IndexError, TypeError) as exc:
                state["schema"] += 1
                if state["schema"] > target.retries:
                    issue = Issue(
                        "invalid_structured_output",
                        "Provider returned invalid structured output. Check the model and token budget.",
                        502,
                    )
                    self._fail(issue, target, stage, state["attempts"])
                    finish(issue.category)
                    raise issue.problem() from None
                messages.append(
                    {
                        "role": "user",
                        "content": "The previous response failed schema validation. Return complete valid JSON."
                        + failed_fields(exc, schema),
                    }
                )
            except APITimeoutError:
                issue = Issue(
                    "connection_timeout",
                    "Provider timed out. Retry or increase LLM_TIMEOUT_SECONDS.",
                    504,
                    True,
                )
                if await give_up(issue):
                    raise issue.problem() from None
            except APIConnectionError as exc:
                issue = classify_connection(exc, target.local)
                if await give_up(issue):
                    raise issue.problem() from None
            except APIStatusError as exc:
                issue = classify_status(exc)
                if await give_up(issue):
                    raise issue.problem() from None

    async def template(self, target, name, data, schema, usage=None, stage="inference"):
        system = prompt(name)
        if schema.__name__ not in REGISTRY[name].schemas:
            raise ValueError(f"Incompatible output schema for {name}.")
        return await self.ask(target, system, data, schema, usage, stage, prompt_id=name)


@cache
def schema_fields(schema):
    shape = provider_schema(schema)
    return {
        field for node in (shape, *shape.get("$defs", {}).values())
        for field in node.get("properties", {})
    }


def failed_fields(exc, schema=Extraction):
    """Where a response broke the schema, so a retry can fix it. Values are not repeated."""
    if not isinstance(exc, ValidationError):
        return ""
    errors = exc.errors(include_url=False, include_context=False, include_input=False)[:5]
    # Unknown property names and mapping keys can contain arbitrary provider text.
    names = schema_fields(schema)
    hints = []
    for error in errors:
        path = ".".join(str(key) if isinstance(key, int) or key in names else "field" for key in error["loc"])
        hints.append(f"{path[:120] or 'response'} ({error['type']})")
    return " Problems: " + "; ".join(hints)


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


def headroom(name, schema, budget):
    """Budget left for request content once the prompt and JSON schema are accounted for."""
    overhead = len(prompt(name)) + len(tight(provider_schema(schema)))
    return max(2000, budget - overhead)


def halves(chunk):
    """Split a chunk for a retry. A lone oversized segment keeps its identifier in both pieces."""
    if len(chunk) > 1:
        middle = len(chunk) // 2
        return [chunk[:middle], chunk[middle:]]
    segment = chunk[0]
    text = segment["text"]
    if len(text) < 2:
        return []
    middle = len(text) // 2
    return [[dict(segment, text=text[:middle])], [dict(segment, text=text[middle:])]]


async def extract_parts(provider, target, chunk, usage, depth=0):
    """Extract one chunk, splitting only when the provider reports overflow or truncation.

    Quotations are still verified against the full original segments, so splitting never changes
    a segment identifier or an evidence reference.
    """
    data = [{k: s[k] for k in ("segment_id", "text")} for s in chunk]
    try:
        return [await provider.template(target, "extract", data, Extraction, usage, "extraction")]
    except Problem as exc:
        limit = getattr(target, "split_depth", 0)
        parts = halves(chunk) if exc.category in OVERSIZED and depth < limit else []
        if not parts:
            raise
        results = []
        for part in parts:
            results.extend(await extract_parts(provider, target, part, usage, depth + 1))
        return results


def evidence(candidate, lookup, sources):
    """Verify a candidate's quotations and flatten its template into stored content.

    The provider fills the canonical template once; the flat acceptance criteria and
    clarification notes the rest of the pipeline reads are derived from it here, so there is
    one authored structure and no second place for the two to disagree.
    """
    content = candidate.model_dump(exclude={"evidence", "template"})
    content["template"] = candidate.template.model_dump()
    # Whether an assumption holds is a reviewer's judgement, never the model's.
    content["template"]["clarifications"]["assumption_status"] = "unvalidated"
    harmonize(content)
    if keep_sources(content, lookup):
        add_note(content, "An unrecognized source reference was removed from the template.")
    refs = []
    for citation in candidate.evidence:
        seg = lookup.get(citation.segment_id)
        if not seg or citation.quote not in seg["text"]:
            add_note(content, "A proposed quotation could not be verified against this source chunk.")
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
        add_note(content, "No verified source evidence. Check before approval.")
    return content, refs


def combine(target, other):
    target[0]["template"] = merge(target[0]["template"], other[0]["template"])
    harmonize(target[0])
    for ref in other[1]:
        if ref not in target[1]:
            target[1].append(ref)


def obligation(content):
    template = content["template"]
    return {
        "category": content["category"],
        "description": content["description"],
        "actor": template["story"]["as_a"]["value"],
        "trigger": template["story"]["trigger"]["value"],
        "goal": template["story"]["i_want_to"]["value"],
        "preconditions": template["story"]["preconditions"],
        "postconditions": template["story"]["postconditions"],
        "behaviours": [r["behaviour"] for r in template["functional"]],
        "in_scope": template["business"]["in_scope"],
        "out_of_scope": template["business"]["out_of_scope"],
        "dependencies": template["metadata"]["dependencies"],
        "constraints": template["business"]["constraints"],
        "criteria": [r["description"] for r in content["acceptance_criteria"]],
    }


async def analyze(provider, target, segments, sources, budget, stage, usage=None):
    rows = []
    summaries = []
    by_obligation = {}
    room = headroom("extract", Extraction, budget)
    for i, chunk in enumerate(batches(segments, room, lambda s: serialized(s["text"]) + 120), 1):
        await stage(f"Analyzing source chunk {i}")
        lookup = {s["segment_id"]: s for s in chunk}
        for result in await extract_parts(provider, target, chunk, usage):
            summaries.append({"session_title": result.session_title, "summary": result.summary})
            for item in result.requirements:
                row = evidence(item, lookup, sources)
                signature = tight(obligation(row[0]))
                duplicate = by_obligation.get(signature)
                if duplicate:
                    combine(duplicate, row)
                else:
                    rows.append(row)
                    by_obligation[signature] = row
    await stage("Consolidating requirements")
    # Compare every block pair so equivalent requirements across distant chunks can meet.
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    comparisons = [dict(obligation(content), title=content["title"]) for content, _ in rows]
    blocks = list(
        batches(
            range(len(rows)),
            headroom("groups", Groups, budget) // 2,
            lambda i: serialized(comparisons[i]) + 50,
        )
    )
    for a, block in enumerate(blocks):
        for b in range(a, len(blocks)):
            ids = block if a == b else block + blocks[b]
            if len(ids) < 2:
                continue
            result = await provider.template(
                target,
                "groups",
                [comparisons[i] for i in ids],
                Groups,
                usage,
                "consolidation",
            )
            assigned = set()
            for group in result.groups:
                if (
                    len(set(group)) != len(group) or assigned.intersection(group)
                    or len(group) < 2 or any(i < 0 or i >= len(ids) for i in group)
                ):
                    raise Problem("Provider returned invalid consolidation indices.", 502)
                assigned.update(group)
                if len({comparisons[ids[i]]["category"] for i in group}) != 1:
                    continue
                for j in group[1:]:
                    parent[root(ids[j])] = root(ids[group[0]])
            for index, note in result.clarification_notes.items():
                if not index.isdecimal() or int(index) >= len(ids):
                    raise Problem("Provider returned an unknown clarification reference.", 502)
                add_note(rows[ids[int(index)]][0], note)
    for i, row in enumerate(rows):
        if root(i) != i:
            combine(rows[root(i)], row)
    while len(summaries) > 1:
        # Pairwise reduction guarantees progress even for long partial summaries.
        summaries = [
            (
                await provider.template(
                    target, "summary", summaries[i : i + 2], SessionSummary, usage, "summary"
                )
            ).model_dump()
            if i + 1 < len(summaries)
            else summaries[i]
            for i in range(0, len(summaries), 2)
        ]
    return summaries[0], [row for i, row in enumerate(rows) if root(i) == i]
