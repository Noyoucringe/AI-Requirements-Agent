"""Turning a testing instruction into a plan a person reviews before anything runs.

A LangGraph graph: check the request, retrieve what could satisfy it, ask the model which
registered scenario matches, check that answer with ordinary code, and assemble the plan. The model
only chooses among registered identifiers; it supplies nothing that is executed. Whatever cannot be
placed exactly is Blocked, with the reason.

Planning is bounded three ways: a per-plan budget of model requests, tokens and cost (on top of the
application's cumulative spend ledger), a fixed number of attempts, and a deadline for the whole
graph. Tracing to any outside service is switched off.
"""

import asyncio
import logging
import re
from typing import Annotated, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import Field, StringConstraints

from ..app.ai import Usage
from ..app.budget import EXHAUSTED, Budget
from ..app.models import Problem, Strict
from ..app.prompt_registry import REGISTRY
from ..app.rag.lexical import BM25
from ..app.requirement_template import AcceptanceCriterion
from .scenarios import SCENARIOS, unavailable

log = logging.getLogger("functional_testing")

PROMPT = "plan_tests"
STAGE = "functional_test_plan"
INSTRUCTION_LIMIT = 2000
ATTEMPTS = 2  # how often the model may be asked again after an inconsistent answer
OUTPUT_TOKENS = 1024
REFERENCE_LIMIT = 5
ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*://|\bwww\.)\S+", re.IGNORECASE)

# Why a plan is Blocked.
NOT_PERMITTED = "not_permitted"
INVALID_INSTRUCTION = "invalid_instruction"
NOTHING_AVAILABLE = "no_scenario_available"
UNSUPPORTED = "unsupported"
AMBIGUOUS = "ambiguous"
INVALID_RESPONSE = "invalid_response"
BUDGET = "budget_exhausted"
UNAVAILABLE = "planner_unavailable"
TIMED_OUT = "timed_out"

Identifier = Annotated[str, StringConstraints(max_length=64)]
Short = Annotated[str, StringConstraints(max_length=200)]


class PlanMatch(Strict):
    """The model's whole say in a plan."""

    decision: Literal["match", "unsupported", "ambiguous"]
    scenario_ids: list[Identifier] = Field(default_factory=list, max_length=5)
    criterion_ids: list[Identifier] = Field(default_factory=list, max_length=50)
    unsupported_requests: list[Short] = Field(default_factory=list, max_length=10)
    question: Annotated[str, StringConstraints(max_length=300)] = ""
    explanation: Annotated[str, StringConstraints(max_length=600)] = ""


class State(TypedDict, total=False):
    instruction: str
    selected: str  # a scenario the person picked: no model is asked
    permitted: bool
    requirements: list  # approved requirements of the chosen project the caller may read
    catalogue: dict  # scenario_id -> scenario, only those that can run here
    target: object
    usage: object
    attempts: int
    correction: str
    answer: object
    retry: bool
    blocked: dict
    plan: dict


def blocked(reason, message, *, question="", unsupported=()):
    return {
        "blocked": {
            "reason": reason,
            "message": message,
            "question": question,
            "unsupported": [item for item in unsupported if item.strip()],
        }
    }


def reference_criteria(instruction, requirements, limit=REFERENCE_LIMIT):
    """The project's approved acceptance criteria that share wording with the instruction.

    Ranked here rather than by the model, and never sent to it. They are shown for the reader to
    compare; a run of a registered scenario does not verify them.
    """
    rows = []
    for requirement in requirements:
        criteria = (requirement.get("template") or {}).get("criteria") or []
        if criteria:
            found = [
                (item.get("ref", ""), AcceptanceCriterion.model_construct(**item).sentence()) for item in criteria
            ]
        else:
            found = [
                (str(number), item.get("description", ""))
                for number, item in enumerate(requirement.get("acceptance_criteria") or [], 1)
            ]
        rows += [
            {
                "requirement_id": requirement["requirement_id"],
                "version": requirement.get("version", 1),
                "title": requirement.get("title", ""),
                "ref": ref,
                "text": text,
            }
            for ref, text in found
            if text.strip()
        ]
    scores = BM25([f"{row['title']} {row['text']}" for row in rows]).scores(instruction)
    ranked = sorted(zip(scores, range(len(rows)), strict=True), key=lambda pair: (-pair[0], pair[1]))
    return [rows[index] for score, index in ranked[:limit] if score > 0]


def correction(invented, catalogue):
    """What to tell the model about an answer that named things which are not registered."""
    criteria = [c.criterion_id for scenario in catalogue.values() for c in scenario.criteria]
    problem = f"Not registered: {', '.join(invented)}." if invented else "A match needs exactly one scenario_id."
    return (
        f"{problem} Copy identifiers exactly. scenario_id must be one of: {', '.join(catalogue)}. "
        f"criterion_id must be one of: {', '.join(criteria)}. If no listed value covers part of the "
        "instruction, decide unsupported and name that part."
    )


class Planner:
    def __init__(self, provider, cfg):
        self.provider, self.cfg = provider, cfg
        graph = StateGraph(State)
        graph.add_node("validate", self.validate)
        graph.add_node("retrieve", self.retrieve)
        graph.add_node("choose", self.choose)
        graph.add_node("match", self.match)
        graph.add_node("review", self.review)
        graph.add_node("assemble", self.assemble)
        graph.add_edge(START, "validate")
        graph.add_conditional_edges("validate", lambda s: END if s.get("blocked") else "retrieve", ["retrieve", END])
        graph.add_conditional_edges(
            "retrieve",
            lambda s: END if s.get("blocked") else "choose" if s.get("selected") else "match",
            ["choose", "match", END],
        )
        graph.add_conditional_edges("choose", lambda s: END if s.get("blocked") else "assemble", ["assemble", END])
        graph.add_conditional_edges("match", lambda s: END if s.get("blocked") else "review", ["review", END])
        graph.add_conditional_edges(
            "review",
            lambda s: "match" if s.get("retry") else END if s.get("blocked") else "assemble",
            ["match", "assemble", END],
        )
        graph.add_edge("assemble", END)
        self.graph = graph.compile()

    # Nodes. Each returns only what it changes.

    def validate(self, state):
        instruction = state["instruction"].strip()
        if not state["permitted"]:
            return blocked(NOT_PERMITTED, "Your role does not allow running functional tests in this scope.")
        if state.get("selected"):
            return {"instruction": "", "attempts": 0}
        if not instruction or len(instruction) > INSTRUCTION_LIMIT:
            return blocked(INVALID_INSTRUCTION, f"Describe the test in 1 to {INSTRUCTION_LIMIT} characters.")
        if ADDRESS.search(instruction):
            return blocked(
                UNSUPPORTED,
                "An address cannot be targeted. Scenarios run only against a throwaway copy of this "
                "application with synthetic people.",
                unsupported=ADDRESS.findall(instruction)[:5],
            )
        return {"instruction": instruction, "attempts": 0}

    def retrieve(self, state):
        catalogue = {key: scenario for key, scenario in SCENARIOS.items() if not unavailable(scenario)}
        if not catalogue:
            reasons = sorted({unavailable(scenario) for scenario in SCENARIOS.values()} - {""})
            return blocked(NOTHING_AVAILABLE, " ".join(reasons) or "No scenario is registered.")
        return {"catalogue": catalogue}

    def choose(self, state):
        """The person's own choice of a registered scenario, in place of the model's."""
        if state["selected"] not in state["catalogue"]:
            return blocked(NOTHING_AVAILABLE, "That scenario cannot run on this server now.")
        answer = PlanMatch(
            decision="match", scenario_ids=[state["selected"]], explanation="You chose this scenario. No model was asked."
        )
        return {"answer": answer}

    async def match(self, state):
        payload = {
            "instruction": state["instruction"],
            "scenarios": [scenario.describe() for scenario in state["catalogue"].values()],
        }
        if state.get("correction"):
            payload["previous_answer_problem"] = state["correction"]
        try:
            answer = await self.provider.template(
                state["target"], PROMPT, payload, PlanMatch, state["usage"], STAGE
            )
        except Problem as exc:
            if exc.category == EXHAUSTED:
                return blocked(BUDGET, exc.message)
            if exc.category == "invalid_structured_output":
                return blocked(INVALID_RESPONSE, exc.message)
            return blocked(UNAVAILABLE, exc.message)
        return {"answer": answer, "attempts": state["attempts"] + 1}

    def review(self, state):
        """Ordinary code decides what the model's answer is allowed to mean."""
        answer, catalogue = state["answer"], state["catalogue"]
        if answer.unsupported_requests or answer.decision == "unsupported":
            # Never drop part of a request quietly: any uncovered part blocks the whole plan.
            return blocked(
                UNSUPPORTED,
                answer.explanation or "No registered scenario verifies this instruction.",
                unsupported=answer.unsupported_requests,
            ) | {"retry": False}
        if answer.decision == "ambiguous":
            return blocked(
                AMBIGUOUS,
                answer.explanation or "The instruction could mean different tests.",
                question=answer.question,
            ) | {"retry": False}
        chosen = list(dict.fromkeys(answer.scenario_ids))
        if len(chosen) > 1 and all(key in catalogue for key in chosen):
            titles = ", ".join(catalogue[key].title for key in chosen)
            return blocked(
                AMBIGUOUS,
                "One plan runs one scenario, and this instruction matches more than one.",
                question=f"Which of these should run first: {titles}?",
            ) | {"retry": False}
        known = chosen and chosen[0] in catalogue
        criteria = [c.criterion_id for c in catalogue[chosen[0]].criteria] if known else []
        invented = [key for key in chosen if key not in catalogue]
        invented += [key for key in answer.criterion_ids if known and key not in criteria]
        if not known or invented:
            if state["attempts"] < ATTEMPTS:
                return {"retry": True, "correction": correction(invented, catalogue)}
            return blocked(
                INVALID_RESPONSE,
                "The planning model did not choose from the registered scenarios and criteria.",
            ) | {"retry": False}
        return {"retry": False}

    def assemble(self, state):
        answer = state["answer"]
        scenario = state["catalogue"][answer.scenario_ids[0]]
        # Marked only when the instruction is about some criteria and not the scenario as a whole.
        wanted = set(answer.criterion_ids)
        if wanted == {c.criterion_id for c in scenario.criteria}:
            wanted = set()
        return {
            "plan": {
                "scenario": dict(scenario.describe(), version=scenario.version),
                # The scenario runs as a whole; `requested` points at what the instruction singled out.
                "criteria": [
                    {
                        "criterion_id": c.criterion_id,
                        "text": c.text,
                        "requested": c.criterion_id in wanted,
                        "steps": list(c.steps),
                        "checks": list(c.checks),
                    }
                    for c in scenario.criteria
                ],
                "reference_criteria": reference_criteria(state["instruction"], state.get("requirements") or []),
                "explanation": answer.explanation,
            }
        }

    # Running the graph.

    def target(self, preferences):
        """The workspace's chosen provider and model, with this task's own tighter limits."""
        name = preferences["provider"]
        model = preferences["models"].get(name) or self.cfg.provider_model(name)
        target = self.cfg.resolve(name, model)
        return target.using(
            temperature=0,
            token_budget=min(target.token_budget, OUTPUT_TOKENS),
            timeout_seconds=min(target.timeout_seconds, self.cfg.functional_tests_plan_timeout_seconds),
            retries=min(target.retries, 1),
            transient_retries=min(target.transient_retries, 1),
            retry_budget_seconds=min(target.retry_budget_seconds, 20.0),
        )

    def budget(self):
        return Budget(
            self.cfg.functional_tests_plan_max_requests,
            self.cfg.functional_tests_plan_max_tokens,
            self.cfg.functional_tests_plan_max_cost_usd,
        )

    def usage(self, preferences, ledger=None):
        """The record of one planning request, with its limits. Made by a caller that must keep the
        record even when planning is cancelled."""
        usage = Usage(preferences.get("provider"))
        usage.budget, usage.ledger = self.budget(), ledger
        return usage

    async def plan(self, instruction, *, permitted, requirements, preferences, usage=None, selected=None):
        """Returns (blocked or plan, usage). Never raises for anything about the instruction or model."""
        usage = usage or self.usage(preferences)
        state = {"instruction": instruction, "permitted": permitted, "requirements": requirements, "usage": usage}
        try:
            if selected:  # needs no provider, so a server without one can still plan
                state["selected"] = selected
            else:
                state["target"] = self.target(preferences)
            with tracing_context(enabled=False):
                result = await asyncio.wait_for(
                    self.graph.ainvoke(state, {"recursion_limit": 6 + 2 * ATTEMPTS}),
                    self.cfg.functional_tests_plan_timeout_seconds,
                )
        except TimeoutError:
            result = blocked(TIMED_OUT, "Planning took longer than its time limit. Try again.")
        except Problem as exc:
            result = blocked(UNAVAILABLE, exc.message)
        except Exception as exc:
            log.warning("test planning failed: %s", type(exc).__name__)
            result = blocked(UNAVAILABLE, "Planning failed. See the server log.")
        return result, usage

    def describe_usage(self, usage):
        """What planning spent, kept with the plan."""
        records = usage.records
        totals = usage.totals()
        return {
            "provider": records[-1].get("provider") if records else None,
            "model": records[-1].get("model") if records else None,
            "requests": sum(r.get("attempts", 0) for r in records),
            "retries": totals["retries"],
            # None when the provider did not report tokens or no price is configured: never zero.
            "tokens": totals["total_tokens"],
            "cost_usd": totals["estimated_cost_usd"],
            "failures": totals["failures"],
            "prompt_version": REGISTRY[PROMPT].version,
        }
