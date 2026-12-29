"""Policy, planning rules, provenance, calculations, memory and secrets."""
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import use_mock

from winchester import db, effects, memory, planner, policy, providers, secrets, settings
from winchester.contracts import OUTPUTS, AgentSpec, fields_schema, validate_output
from winchester.models import Evidence, Goal, Memory, Outcome, Preauthorization
from winchester.review import goal_progress
from winchester.scheduler import next_time
from winchester.tools.builtin import calculate


def decide(tier, tool="t", granted=("t",), permission="draft", tainted=False, args=None, egress=False, dry=False, **st):
    with db.session() as s:
        return policy.decide(s, settings.Settings(**st), tool=tool, tier=tier, args=args or {}, egress=egress,
                             granted_tools=list(granted), permission=permission, tainted=tainted, dry_run=dry)


@pytest.mark.parametrize("tier,kw,want", [
    ("read", {}, "allow"), ("draft", {}, "allow"),
    ("read", {"granted": ()}, "block"),
    ("read", {"egress": True, "web_access": False}, "block"),
    ("reversible_write", {}, "approve"),
    ("reversible_write", {"permission": "reversible_write"}, "allow"),
    ("reversible_write", {"permission": "reversible_write", "tainted": True}, "approve"),
    ("reversible_write", {"permission": "reversible_write", "dry": True}, "block"),
    ("external", {"permission": "reversible_write"}, "approve"),
    ("external", {"dry": True}, "block"),
    ("high_impact", {"permission": "reversible_write"}, "block"),
    ("made_up", {}, "block"),
])
def test_policy_matrix(tier, kw, want):
    assert decide(tier, **kw).outcome == want


def test_preauthorization_is_narrow():
    def add(**kw):
        with db.session() as s:
            s.add(Preauthorization(**{"tool": "t", "match": {"to": "a"}, "uses_left": 1, "expires_at": db.now() + timedelta(hours=1)} | kw))
    add()
    assert decide("external", args={"to": "a", "text": "x"}).outcome == "allow"
    assert decide("external", args={"to": "b"}).outcome == "approve"
    assert decide("external", args={"to": "a"}, tainted=True).outcome == "approve"  # injection cannot ride on it
    assert decide("external", tool="u", granted=("u",), args={"to": "a"}).outcome == "approve"
    add(tool="v", expires_at=db.now() - timedelta(seconds=1))
    assert decide("external", tool="v", granted=("v",), args={"to": "a"}).outcome == "approve"


@pytest.mark.parametrize("name", ["purchase_item", "sendPayment", "place_order", "wire.transfer", "stripe_refund", "buy", "transferFunds"])
def test_money_tools_cannot_be_declared_safe(name):
    assert policy.effective_tier(name, "read", True) == "high_impact"


def test_ordinary_tools_keep_their_tier():
    for name in ("list_meetings", "display", "search_buyers", "design_page"):
        assert policy.effective_tier(name, "read", True) == "read"
    assert policy.effective_tier("x", "nonsense", True) == "external"


def test_facts_from_the_prd_demo():
    f = planner.facts("I want to build a business that can generate $1 million in annual revenue. Help me find the best path.")
    assert (f["target_value"], f["metric"], f["period"], f["business"]) == (1_000_000, "revenue", "year", True)
    assert "timeframe" not in f


@pytest.mark.parametrize("text,value", [("make a million dollars", 1e6), ("earn $5k", 5000), ("reach $250,000 in profit", 250_000),
                                        ("$1.5m revenue", 1.5e6), ("read 3 books", None), ("a business meeting", None)])
def test_money(text, value):
    assert planner.facts(text).get("target_value") == value


def test_timeframes():
    t = date(2026, 1, 31)
    assert planner.timeframe("in 1 month", t)["deadline"] == "2026-02-28"
    assert planner.timeframe("within two years", t)["deadline"] == "2028-01-31"
    assert planner.timeframe("by 2027", t)["deadline"] == "2027-12-31"
    assert planner.timeframe("sometime", t) == {}


def test_questions_only_when_essential():
    assert planner.essential_questions({"kind": "task"}) == []
    ids = [q["id"] for q in planner.essential_questions({"kind": "goal", "target_value": 1, "metric": "revenue", "business": True})]
    assert ids == ["metric", "timeframe", "resources"]
    assert planner.essential_questions({"kind": "goal", "timeframe": "in 1 year"}) == []


def test_plan_repair_survives_a_confused_model():
    raw = {"summary": "s", "tasks": [
        {"key": "t1", "title": "Look up prices", "mission": "find prices now", "kind": "research", "depends_on": ["t1", "t9"], "tools": []},
        {"key": "t2", "title": "Look up prices", "mission": "duplicate of it", "kind": "text", "depends_on": [], "tools": []},
        {"key": "t3", "title": "Write it up", "mission": "write the summary", "kind": "text", "depends_on": ["t1"], "tools": ["rm -rf"]},
        {"key": "t4", "title": "Also this", "mission": "something separate", "kind": "text", "depends_on": ["t3", "t4"], "tools": []},
        {"key": "t5", "title": "And that", "mission": "another separate one", "kind": "text", "depends_on": ["t1"], "tools": []}]}
    p = planner.repair(raw, ["web.search", "web.fetch"], [], 6)
    by = {t.key: t for t in p.tasks}
    assert by["look-up-prices"].depends_on == [] and by["look-up-prices"].tools == ["web.search", "web.fetch"]
    assert by["write-it-up"].depends_on == ["look-up-prices"] and by["write-it-up"].tools == []
    assert by["also-this"].depends_on == ["write-it-up"]
    assert p.tasks[-1].key == "bring-together" and len(p.repairs) >= 3


def test_citations_are_checked_not_trusted():
    text = "In 2025 the median clinic paid $312 a month for scheduling software."
    ledger = {"S1": Evidence(ref="S1", url="u", text=text)}
    out = effects.check_sources({"findings": [
        {"claim": "a", "sources": ["S1"], "quote": "the median clinic paid $312 a month"},
        {"claim": "b", "sources": ["S1", "S7"], "quote": "clinics love paying more every single month"},
        {"claim": "c", "sources": ["S9"], "quote": ""}]}, ledger)["findings"]
    assert [f["support"] for f in out] == ["quoted", "cited", "unsupported"]
    assert out[1]["sources"] == ["S1"] and out[1]["quote"] == "" and out[2]["sources"] == []


def test_unit_economics():
    sc = {"price_per_month": 100, "gross_margin_pct": 80, "monthly_churn_pct": 5, "cost_to_win_customer": 400}
    r = effects.unit_economics(sc, 1_000_000, "revenue", "year")
    assert r["customers_needed"] == 834 and r["lifetime_gross_profit"] == 1600 and r["ltv_to_cac"] == 4 and r["payback_months"] == 5
    assert r["new_customers_per_month_to_hold"] == 42
    assert effects.unit_economics(sc, 1_000_000, "profit", "year")["customers_needed"] == 1042


def test_calculator():
    assert calculate("1,000,000 / (49 * 12)") == pytest.approx(1700.68, abs=0.01)
    for bad in ("__import__('os')", "9**9**9", "a+1", "(1).real"):
        with pytest.raises((ValueError, SyntaxError)):
            calculate(bad)


def test_progress_counts_only_recorded_outcomes():
    today = date(2026, 6, 1)
    with db.session() as s:
        g = Goal(title="g", metric="profit", target_value=1000, period="year")
        s.add(g)
        s.flush()
        for kind, v, ago in [("revenue", 500, 10), ("cost", 100, 10), ("revenue", 900, 400), ("conversation", 1, 5), ("conversation", 1, 5), ("customer", 1, 1)]:
            s.add(Outcome(goal_id=g.id, kind=kind, value=v, occurred_on=today - timedelta(days=ago)))
        s.flush()
        p = goal_progress(s, g, today)
    assert p["current"] == 400 and p["percent"] == 40 and p["conversion_pct"] == 50 and p["totals"]["revenue"] == 1400


def test_agent_contract_required():
    ok = {"name": "x", "mission": "do something useful"}
    AgentSpec(**ok, output_schema=fields_schema([{"name": "answer", "type": "text"}]))
    for bad in ({}, {"type": "object", "properties": {}}, {"type": "nope"}, {"type": "object", "properties": {"a": {}}, "required": ["b"]}):
        with pytest.raises(ValueError):
            AgentSpec(**ok, output_schema=bad)
    with pytest.raises(ValueError):
        AgentSpec(**ok, permission="external", output_schema=fields_schema([{"name": "a", "type": "text"}]))


def test_mock_samples_satisfy_every_contract():
    for name, schema in OUTPUTS.items():
        assert validate_output(schema, providers.sample(schema)) is None, name


# ---------------------------------------------------------------- memory

def test_memory_search_versions_merge_delete():
    with db.session() as s:
        a = memory.create(s, title="Skills", content="I teach piano to adults", standing="confirmed", sensitivity="public", confidence=1)
        b = memory.create(s, title="Guess", content="May like jazz", standing="inferred", sensitivity="sensitive", confidence=.3)
        aid, bid = a.id, b.id
    with db.session() as s:
        assert [m.id for m in memory.search(s, "pianos")] == [aid]
        memory.search(s, '" OR * NEAR(')  # hostile syntax must not raise
        memory.update(s, s.get(Memory, aid), {"content": "I teach violin"})
    with db.session() as s:
        assert memory.search(s, "piano") == [] and memory.search(s, "violin")[0].version == 2
        m = memory.merge(s, s.get(Memory, aid), s.get(Memory, bid))
        assert (m.standing, m.sensitivity, m.confidence) == ("inferred", "sensitive", .3)  # merging never upgrades trust
    with db.session() as s:
        s.delete(s.get(Memory, aid))
    with db.session() as s:
        assert memory.search(s, "violin jazz") == []


def test_context_rules():
    with db.session() as s:
        for level in ("public", "personal", "sensitive"):
            memory.create(s, title=f"{level} budget", content="budget", sensitivity=level)
    def titles(local, egress, **kw):
        with db.session() as s:
            used, held = memory.select_context(s, settings.Settings(**kw), "budget", None, model_is_local=local, has_egress=egress)
            return sorted(m["title"].split()[0] for m in used), len(held)
    assert titles(True, False) == (["personal", "public", "sensitive"], 0)
    assert titles(True, True) == (["personal", "public"], 1)
    assert titles(False, False) == (["public"], 2)
    assert titles(False, False, cloud_share_personal=True) == (["personal", "public"], 1)


def test_redaction():
    v = secrets.redact({"api_key": "abc", "note": "use " + "sk-" + "a1" * 12, "n": 3, "l": ["ghp_abcdefghijklmnopqrstuvwxyz"]})
    assert v == {"api_key": "[redacted]", "note": "use [redacted]", "n": 3, "l": ["[redacted]"]}


def test_settings_reject_unsafe_values():
    for bad in ({"ollama_url": "http://10.0.0.5:11434"}, {"timezone": "Mars/Base"}, {"workspace_dir": "~"}, {"workspace_dir": "/"}, {"host": "0.0.0.0"}):
        with pytest.raises(ValueError):
            settings.Settings(**bad)


# ---------------------------------------------------------------- recurrence

def utc(*a):
    return datetime(*a, tzinfo=UTC)


def test_cron_keeps_wall_clock_across_dst():
    tz = "America/New_York"
    assert next_time("cron", "0 9 * * *", tz, utc(2026, 3, 7, 15)) == utc(2026, 3, 8, 13)  # EDT
    assert next_time("cron", "0 9 * * *", tz, utc(2026, 10, 31, 14)) == utc(2026, 11, 1, 14)  # EST
    # 02:30 does not exist on 8 March: runs at 03:30 local
    assert next_time("cron", "30 2 * * *", tz, utc(2026, 3, 8, 5)) == utc(2026, 3, 8, 7, 30)
    # 01:30 happens twice on 1 November: runs once
    first = next_time("cron", "30 1 * * *", tz, utc(2026, 11, 1, 4))
    assert first == utc(2026, 11, 1, 5, 30)
    assert next_time("cron", "30 1 * * *", tz, first) == utc(2026, 11, 2, 6, 30)


def test_cron_always_moves_forward():
    for start in (utc(2026, 3, 8, 4), utc(2026, 11, 1, 3)):
        t = start
        for _ in range(60):
            n = next_time("cron", "*/15 * * * *", "America/New_York", t)
            assert n > t
            t = n


def test_cloud_models_need_permission():
    use_mock()
    with pytest.raises(policy.PolicyError):
        policy.check_model(settings.load(), is_local=False, label="x")
    assert providers._is_ollama_cloud({"name": "gpt-oss:120b-cloud"}) and providers._is_ollama_cloud({"name": "a", "remote_host": "ollama.com"})
    assert not providers._is_ollama_cloud({"name": "qwen2.5:3b"})


def test_strict_schema_for_claude():
    s = providers.strict_schema({"type": "object", "properties": {"a": {"type": "object"}, "b": {"type": "array", "maxItems": 3, "items": {"type": "string", "minLength": 1}}}, "required": ["a"]})
    assert s["additionalProperties"] is False and s["properties"]["a"]["type"] == "string"
    assert "maxItems" not in json.dumps(s) and "minLength" not in json.dumps(s)


def test_title_guard():
    p = "I want to build a business that can generate $1 million in annual revenue."
    assert planner.title("Request Restatement", p, planner.facts(p)) == "Reach $1,000,000 a year"
    assert planner.title("Build a $1M business", p, planner.facts(p)) == "Build a $1M business"
    assert planner.title("User Request", "Learn Spanish", {}) == "Learn Spanish"


def test_off_topic_search_results_are_dropped():
    from winchester.tools.builtin import on_topic
    hits = [{"title": "Zumwalt-class destroyer", "text": "an expensive ship"},
            {"title": "Appointment scheduling software", "text": "used by dental offices"}]
    assert on_topic("dental appointment scheduling", hits) == hits[1:]


def test_drafts_may_not_pitch_the_users_own_target():
    from winchester.models import Goal, Task
    goal, task = Goal(title="x", target_value=1_000_000), Task(kind="assets")
    assert effects.draft_problem(task, {"assets": [{"title": "Hi", "body": "earn $1 million a year"}]}, goal)
    assert not effects.draft_problem(task, {"assets": [{"title": "Hi", "body": "save $100 a month"}]}, goal)


def test_fractions_written_for_percentages_are_corrected():
    from winchester.models import Task
    out = effects.percentages(Task(kind="unit_economics"), {"scenarios": [{"gross_margin_pct": 0.6, "monthly_churn_pct": 0.05},
                                                                          {"gross_margin_pct": 60, "monthly_churn_pct": 2}]})
    assert out["scenarios"] == [{"gross_margin_pct": 60, "monthly_churn_pct": 5}, {"gross_margin_pct": 60, "monthly_churn_pct": 2}]


def test_plan_changes_steer_the_business_template():
    plan = planner.business_template({"outcome": "Earn", "target_value": 1e6, "metric": "revenue", "period": "year"})
    keys = [t.key for t in plan.tasks]
    out = planner.steer(plan, web_access=False, feedback="Focus on dentists")
    assert [t.key for t in out.tasks] == keys and all("dentists" in t.mission for t in out.tasks if t.kind != "review_schedule")
    assert not any(t.tools or t.min_tool_calls for t in out.tasks) and out.repairs


@pytest.mark.parametrize("kind", list(OUTPUTS))
def test_bounded_answers_always_fit(kind):
    def longest(s):
        if "enum" in s:
            return max(len(str(x)) for x in s["enum"])
        if s.get("type") == "object":
            return sum(longest(v) + len(k) + 6 for k, v in s["properties"].items())
        if s.get("type") == "array":
            return s["maxItems"] * (longest(s["items"]) + 2)
        return s.get("maxLength", 12)
    schema = dict(OUTPUTS[kind])
    limited = json.loads(json.dumps(schema).replace('"items": {"type": "string"}, "maxItems": 5', '"items": {"type": "string", "enum": ["S10"]}, "maxItems": 5'))
    assert longest(providers.bound(limited, 6600)) < 2200 * 4
    assert validate_output(providers.bound(schema, 6600), providers.sample(schema)) is None


def test_losing_economics_are_said_plainly():
    from winchester.models import Task
    sc = {"name": "X", "reasoning": "r", "price_per_month": 10, "gross_margin_pct": 50, "monthly_churn_pct": 20, "cost_to_win_customer": 300}
    sc["calculated"] = effects.unit_economics(sc, 1e6, "revenue", "year")
    assert "loses money" in effects.render(Task(kind="unit_economics", title="U"), {"summary": "s", "scenarios": [sc]})


@pytest.mark.parametrize("title,want", [("Day 1-5", "Call five clinics"), ("Day 1-5: Call clinics", "Call clinics"), ("Week 2-3", "Call five clinics"),
                                        ("Day 3 - Send offer", "Send offer"), ("Call clinics", "Call clinics")])
def test_plan_item_titles(title, want):
    assert effects.item_title(title, "Call five clinics. Take notes.") == want
