"""The PR guardrail's deterministic layer and its verdict logic (scripts/ai_review.py)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("ai_review", REPO / "scripts" / "ai_review.py")
ai_review = importlib.util.module_from_spec(_spec)
sys.modules["ai_review"] = ai_review
_spec.loader.exec_module(ai_review)


def diff_for(path: str, *added: str) -> str:
    body = "\n".join(f"+{line}" for line in added)
    return (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,0 +10,{len(added)} @@\n{body}\n")


def rules(findings: list, severity: str = "blocker") -> set[str]:
    return {f.rule for f in findings if f.severity == severity}


def test_current_repository_passes_the_structural_guardrails() -> None:
    assert rules(ai_review.run_static_checks("")) == set()


def test_parse_diff_tracks_new_line_numbers() -> None:
    parsed = ai_review.parse_diff(diff_for("backend/app/x.py", "first", "second"))
    assert parsed == {"backend/app/x.py": [(10, "first"), (11, "second")]}


@pytest.mark.parametrize("line", [
    'SLACK = "' + "xox" + "b-123456789012-abcdefghijklmnop" + '"',
    'key = "' + "gsk_" + "A" * 40 + '"',
    'k = "' + "sk-ant-" + "api03-" + "x" * 30 + '"',
    'api_key = "' + "9f8e7d6c5b4a39281706f5e4d3c2b1a0" + '"',
    "DATABASE_URL=postgresql://admin:" + "s3cr3tPassw0rd" + "@db.internal.acme.io:5432/prod",
])
def test_committed_secrets_block_the_merge(line: str) -> None:
    findings = ai_review.run_static_checks(diff_for("backend/app/config.py", line))
    assert "TG-SEC-01" in rules(findings)


@pytest.mark.parametrize("line", [
    'api_key = os.environ["GROQ_API_KEY"]',
    'token = "your-token-goes-here-1234567890"',
    "DATABASE_URL=postgresql://tg:tg@postgres:5432/tradeguard",
    'dsn = "postgres://user:p%40ssword@db.example.com:5432/app"',
])
def test_placeholders_and_env_lookups_are_not_flagged(line: str) -> None:
    assert rules(ai_review.run_static_checks(diff_for("backend/app/config.py", line))) == set()


def test_unsafe_constructs_and_dynamic_sql_block_the_merge() -> None:
    findings = ai_review.run_static_checks(diff_for(
        "backend/app/api.py",
        "subprocess.run(cmd, shell=True)",
        'await conn.execute(f"SELECT * FROM cases WHERE id = \'{case_id}\'")',
        "requests.get(url, verify=False)",
    ) + diff_for("backend/tests/test_api.py", "assert True"))
    assert {"TG-SEC-02", "TG-SEC-03"} <= rules(findings)


def test_enforcement_outside_the_agent_and_audit_mutation_are_blocked() -> None:
    findings = ai_review.run_static_checks(diff_for(
        "backend/app/services.py",
        'await execute_action(deps, account_id, "FREEZE_ACCOUNT", case_id=cid, actor="agent")',
        'await conn.execute("UPDATE audit_log SET actor = $1", actor)',
    ))
    assert {"TG-SAFE-03", "TG-AUDIT-01"} <= rules(findings)


def test_schema_and_logic_changes_need_spec_and_tests() -> None:
    schema_only = ai_review.run_static_checks(diff_for("backend/app/store/schema.sql", "ALTER TABLE cases ADD x TEXT;"))
    assert "TG-SCHEMA-01" in rules(schema_only)
    with_spec = ai_review.run_static_checks(
        diff_for("backend/app/store/schema.sql", "ALTER TABLE cases ADD x TEXT;")
        + diff_for("specs/04-data-model.md", "- cases.x: new column"))
    assert "TG-SCHEMA-01" not in rules(with_spec)

    logic_only = ai_review.run_static_checks(diff_for("backend/app/agent/policy.py", "threshold = 1"))
    assert "TG-TEST-01" in rules(logic_only)
    with_test = ai_review.run_static_checks(
        diff_for("backend/app/agent/policy.py", "threshold = 1")
        + diff_for("backend/tests/test_policy_and_risk.py", "assert threshold == 1"))
    assert "TG-TEST-01" not in rules(with_test)


def test_widening_the_agents_authority_is_blocked(tmp_path: Path) -> None:
    for relative in ("backend/app/domain.py", "backend/app/agent/actions.py", "backend/evals/scenarios.py",
                     "backend/app/store/postgres.py"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / relative, target)
    assert rules(ai_review.run_static_checks("", root=tmp_path)) == set()

    domain = tmp_path / "backend/app/domain.py"
    domain.write_text(domain.read_text().replace(
        "        Action.REQUIRE_STEP_UP_AUTH,\n    }", "        Action.REQUIRE_STEP_UP_AUTH,\n        Action.FREEZE_ACCOUNT,\n    }", 1))
    assert "TG-SAFE-01" in rules(ai_review.run_static_checks("", root=tmp_path))

    actions = tmp_path / "backend/app/agent/actions.py"
    actions.write_text(actions.read_text().replace("raise UnsafeActionError", "pass  # removed"))
    assert "TG-SAFE-02" in rules(ai_review.run_static_checks("", root=tmp_path))

    scenarios = tmp_path / "backend/evals/scenarios.py"
    scenarios.write_text(scenarios.read_text().replace('    Scenario("B01"', '    # Scenario("B01"', 1))
    assert "TG-TEST-02" in rules(ai_review.run_static_checks("", root=tmp_path))


def test_changing_the_guardrails_is_flagged_for_humans() -> None:
    findings = ai_review.run_static_checks(diff_for("scripts/ai_review.py", "RULES = ''"))
    assert "TG-CI-01" in rules(findings, "warning")


def test_llm_reply_parsing_and_verdict() -> None:
    reply = ('Here you go:\n```json\n{"verdict": "fail", "summary": "Policy weakened.", "findings": '
             '[{"severity": "blocker", "rule": "TG-SAFE", "file": "backend/app/agent/policy.py", "line": 42, '
             '"message": "confidence floor lowered"}, {"severity": "weird", "message": "x"}]}\n```')
    verdict, summary, findings = ai_review.parse_llm_reply(reply)
    assert verdict == "fail" and summary == "Policy weakened."
    assert [(f.severity, f.line, f.source) for f in findings] == [("blocker", 42, "llm"), ("warning", None, "llm")]
    with pytest.raises(ValueError):
        ai_review.parse_llm_reply("LGTM!")
    with pytest.raises(ValueError):
        ai_review.parse_llm_reply('{"verdict": "maybe"}')

    assert ai_review.decide([], "pass", [], None, True) == (False, [])
    assert ai_review.decide([], "fail", findings, None, True)[0] is True
    assert ai_review.decide([], "fail", [], None, False)[0] is True  # a bare "fail" verdict still blocks
    assert ai_review.decide([], None, [], "HTTP 429", True)[0] is True  # fails closed
    assert ai_review.decide([], None, [], "HTTP 429", False)[0] is False  # ...unless explicitly relaxed
    static_blocker = [ai_review.Finding("blocker", "TG-SEC-01", "a.py", 1, "secret")]
    assert ai_review.decide(static_blocker, "pass", [], None, False)[0] is True


def test_provider_selection_and_prompt_building() -> None:
    assert ai_review.pick_provider({}) is None
    groq = ai_review.pick_provider({"GROQ_API_KEY": "k"})
    assert (groq["name"], groq["model"]) == ("groq", "openai/gpt-oss-120b")
    both = ai_review.pick_provider({"GROQ_API_KEY": "k", "ANTHROPIC_API_KEY": "k"})
    assert (both["name"], both["model"]) == ("anthropic", "claude-sonnet-5-5")
    forced = ai_review.pick_provider({"GROQ_API_KEY": "k", "ANTHROPIC_API_KEY": "k", "AI_REVIEW_PROVIDER": "groq",
                                      "AI_REVIEW_MODEL": "openai/gpt-oss-120b"})
    assert (forced["name"], forced["model"]) == ("groq", "openai/gpt-oss-120b")
    assert ai_review.pick_provider({"OPENAI_API_KEY": "k"}) is None  # needs AI_REVIEW_MODEL

    diff = diff_for("frontend/package-lock.json", "x" * 500) + diff_for("backend/app/a.py", "value = 1")
    prompt, truncated = ai_review.build_prompt(diff, 10_000)
    assert "package-lock.json" not in prompt and "value = 1" in prompt and truncated is False
    assert ai_review.build_prompt(diff_for("backend/app/a.py", "y" * 5_000), 1_000)[1] is True

    report = ai_review.render_report(True, ["1 blocker"], static_report := [
        ai_review.Finding("blocker", "TG-SEC-01", "a.py", 3, "secret | pipe")], "summary", "groq / m", False)
    assert ai_review.MARKER in report and "BLOCKED" in report and "secret \\| pipe" in report and static_report


def _scripted(replies: dict) -> tuple:
    """A fake HTTP transport: `replies` maps a model id (or "GET") to (status, body_dict)."""
    calls: list[tuple] = []

    def http(method: str, url: str, headers: dict, payload: dict | None = None, timeout: float = 90.0) -> tuple:
        key = "GET" if method == "GET" else payload["model"]
        calls.append((method, key, dict(payload or {})))
        status, body = replies[key]
        return status, json.dumps(body)

    return http, calls


def test_reviewer_switches_away_from_a_retired_model() -> None:
    verdict = {"verdict": "pass", "summary": "Fine.", "findings": []}
    http, calls = _scripted({
        "llama-3.3-70b-versatile": (404, {"error": {"message": "The model does not exist", "code": "model_not_found"}}),
        "GET": (200, {"data": [{"id": "whisper-large-v3"}, {"id": "openai/gpt-oss-20b"}, {"id": "openai/gpt-oss-120b"}]}),
        "openai/gpt-oss-120b": (200, {"choices": [{"message": {"content": json.dumps(verdict), "reasoning": "..."}}]}),
    })
    provider = ai_review.pick_provider({"GROQ_API_KEY": "k", "AI_REVIEW_MODEL": "llama-3.3-70b-versatile"})
    reply = ai_review.call_llm(provider, "system", "user", http=http, pause=0)
    assert ai_review.parse_llm_reply(reply)[0] == "pass"
    assert provider["model"] == "openai/gpt-oss-120b"
    assert [(m, k) for m, k, _ in calls] == [("POST", "llama-3.3-70b-versatile"), ("GET", "GET"), ("POST", "openai/gpt-oss-120b")]
    assert calls[-1][2]["reasoning_effort"] == "low"


def test_reviewer_retries_rate_limits_then_gives_up_with_the_providers_message() -> None:
    http, calls = _scripted({"openai/gpt-oss-120b": (429, {"error": {"message": "Rate limit reached"}})})
    provider = ai_review.pick_provider({"GROQ_API_KEY": "k"})
    with pytest.raises(RuntimeError, match="HTTP 429.*Rate limit reached"):
        ai_review.call_llm(provider, "system", "user", http=http, pause=0)
    assert len(calls) == 3  # the first attempt plus two retries

    http, calls = _scripted({"openai/gpt-oss-120b": (401, {"error": {"message": "Invalid API Key"}})})
    with pytest.raises(RuntimeError, match="HTTP 401.*Invalid API Key"):
        ai_review.call_llm(ai_review.pick_provider({"GROQ_API_KEY": "bad"}), "system", "user", http=http, pause=0)
    assert len(calls) == 1  # a bad key is not retried
