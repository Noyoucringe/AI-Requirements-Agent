"""The operator transition to exclusive roles: preview is read-only, apply is additive and idempotent.

Isolated database, synthetic people. The application is running while these tests call the tool's
``run`` directly, so the CLI's lock and backup are covered by the reset-tool tests instead.
"""

import asyncio

import pytest
from pymongo import MongoClient

from backend import migrate_onboarding
from backend.app.models import Problem

from .rbac_world import email, open_world, populate

SU = email("su")


@pytest.fixture
def world(provider_server):
    with open_world(provider_server[0]) as world:
        populate(world)
        yield world


def tool(world, apply):
    cfg = world.cfg
    return asyncio.run(
        migrate_onboarding.run(cfg.mongodb_uri.get_secret_value(), cfg.mongodb_database, cfg, {SU}, apply)
    )


def conflicted(world):
    """The Super User also holds Business Analyst on a project they own, as the live workspace did."""
    project = world.ids["PA1"]
    world.grant("su", "business_analyst", "project", project)
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[world.cfg.mongodb_database].projects.update_one(
            {"project_id": project}, {"$set": {"owner_account_id": world.account_id("su")}}
        )
    return project


def snapshot(world):
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
        db = mongo[world.cfg.mongodb_database]
        return {n: sorted(map(str, db[n].find({}))) for n in db.list_collection_names() if n not in {"audit_logs", "roles", "schema_metadata"}}


def test_the_preview_changes_nothing_and_names_each_change(world):
    project = conflicted(world)
    before = snapshot(world)
    report = tool(world, False)
    assert snapshot(world) == before
    assert [(r["email"], r["role_id"], r["scope_id"]) for r in report["retire"]] == [(SU, "business_analyst", project)]
    # PA1 still has its own Business Analyst; the Super User's other project does not.
    assert [r["project_id"] for r in report["needs_operational_ba"]] == [world.ids["PA2"]]
    assert "counts_after" not in report


def test_applying_retires_the_extra_role_and_keeps_history_and_ownership(world):
    project = conflicted(world)
    held = world.find("memberships", {"account_id": world.account_id("su"), "role_id": "business_analyst"})[0]
    counts = {n: world.count(n) for n in ("requirements", "requirement_revisions", "projects", "accounts", "memberships")}
    report = tool(world, True)
    assert report["changed_collections"].get("audit_logs")
    assert set(report["changed_collections"]) <= {"audit_logs"}
    after = world.find("memberships", {"membership_id": held["membership_id"]})[0]
    assert (after["status"], after["current"]) == ("removed", False)
    assert after["removal_reason"] and after["account_id"] == held["account_id"]
    assert counts == {n: world.count(n) for n in counts}  # nothing deleted, nothing added
    assert world.find("projects", {"project_id": project})[0]["owner_account_id"] == world.account_id("su")
    assert world.find("accounts", {"_id": SU})[0]["primary_role"] == "organization_super_user"
    assert report["states_after"][SU] == "active"
    assert report["states_after"][email("ba")] == "active"
    audited = world.find("audit_logs", {"action": "access.retire_for_exclusive_role"})
    assert len(audited) == 1 and audited[0]["resource_id"] == held["membership_id"]


def test_applying_twice_changes_nothing_the_second_time(world):
    conflicted(world)
    tool(world, True)
    first = snapshot(world)
    audits = world.count("audit_logs")
    report = tool(world, True)
    assert snapshot(world) == first and world.count("audit_logs") == audits
    assert report["retire"] == []


def test_it_never_promotes_and_never_touches_another_account(world):
    with pytest.raises(Problem):
        asyncio.run(
            migrate_onboarding.run(
                world.cfg.mongodb_uri.get_secret_value(), world.cfg.mongodb_database, world.cfg, {email("ba")}, True
            )
        )
    assert world.find("memberships", {"account_id": world.account_id("ba")})[0]["current"] is True
    conflicted(world)
    before = {k: world.find("memberships", {"account_id": world.account_id(k)}) for k in ("ba", "qe", "po")}
    tool(world, True)
    assert before == {k: world.find("memberships", {"account_id": world.account_id(k)}) for k in before}


def test_an_account_holding_two_other_roles_is_reported_not_changed(world):
    world.grant("ba", "quality_engineer", "project", world.ids["PB1"])
    report = tool(world, True)
    assert [r["email"] for r in report["multi_role"]] == [email("ba")]
    assert all(m["current"] for m in world.find("memberships", {"account_id": world.account_id("ba")}))
