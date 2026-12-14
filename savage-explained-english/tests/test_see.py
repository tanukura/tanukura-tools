from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from savage_explained_english.cli import app
from savage_explained_english.code_puppy_plugin import (
    install_into_code_puppy,
    see_audit_path,
    see_audit_text,
    see_init_glossary,
    see_rules_info,
    see_when_to_use,
)
from savage_explained_english.engine import advise_when_to_use, audit_path, audit_text
from savage_explained_english.glossary import build_preset_glossary, load_glossary

runner = CliRunner()


def test_detects_jargon_buzzwords_terms_and_noun_stacks() -> None:
    glossary = build_preset_glossary("storyarch-web")
    bad_copy = (
        "Leverage the story arc continuity validation engine status in order to seamlessly "
        "claim your Architect Pass and link accounts in the database using your OTP payload."
    )
    report = audit_text(bad_copy, profile="web", glossary=glossary)

    assert not report.passed
    rules = set(report.summary_by_rule.keys())
    assert "SEE-TERM" in rules
    assert "SEE-JARGON" in rules
    assert "SEE-BUZZWORD" in rules
    assert "SEE-NOUN-STACK" in rules
    assert "SEE-LEN" in rules


def test_clean_see_80_20_html_passes() -> None:
    glossary = build_preset_glossary("storyarch-web")
    html = """
    <!doctype html>
    <html>
      <body>
        <section class="hero">
          <h1>Map your story in one place.</h1>
          <p class="hero-sub">Think of it as a quiet safety net while your world grows.</p>
        </section>
        <form>
          <label for="email">Email Address</label>
          <input id="email" placeholder="Enter your email address" />
          <button type="submit">Send 6-Digit Access Key</button>
          <p>Enter your 6-digit access key to start.</p>
          <p>Check your inbox if the email does not arrive.</p>
          <p>Copy your Friend Invite Link to play with friends.</p>
          <p>Select a chapter to open your Story Arc.</p>
          <p>Save your changes before leaving this screen.</p>
        </form>
      </body>
    </html>
    """
    report = audit_text(html, format_hint="html", profile="web", glossary=glossary)
    assert report.error_count == 0
    assert report.passed
    assert report.score >= 90
    assert report.split.split_status == "on_target"


def test_approved_term_does_not_self_flag_banned_substring() -> None:
    glossary = build_preset_glossary("storyarch-web")
    # "6-digit key" is banned, but "6-digit access key" is approved and must NOT trigger SEE-TERM
    report = audit_text(
        "Enter your 6-digit access key to start playing.",
        profile="web",
        glossary=glossary,
    )
    assert "SEE-TERM" not in report.summary_by_rule
    assert report.passed


def test_error_profile_flags_vague_dead_end_error() -> None:
    report = audit_text("Oops!", profile="errors")
    assert "SEE-ACTION" in report.summary_by_rule

    clear = audit_text("Enter a valid email address.", profile="errors")
    assert "SEE-ACTION" not in clear.summary_by_rule
    assert clear.passed


def test_python_extractor_audits_http_exception_details(tmp_path: Path) -> None:
    py_file = tmp_path / "routes.py"
    py_file.write_text(
        'from fastapi import HTTPException\n'
        'def check():\n'
        '    raise HTTPException(status_code=400, detail="Verify your OTP payload in the database.")\n',
        encoding="utf-8",
    )
    glossary = build_preset_glossary("storyarch-web")
    report = audit_path(py_file, profile="errors", glossary=glossary)
    assert not report.passed
    assert "SEE-JARGON" in report.summary_by_rule
    assert "SEE-TERM" in report.summary_by_rule


def test_js_template_extractor_catches_innerhtml_copy(tmp_path: Path) -> None:
    js_file = tmp_path / "modal.js"
    js_file.write_text(
        "bodyEl.innerHTML = `<p>Claim your Architect Pass to link accounts in the database.</p>`;\n",
        encoding="utf-8",
    )
    glossary = build_preset_glossary("storyarch-web")
    report = audit_path(js_file, profile="web", glossary=glossary)
    assert not report.passed
    assert "SEE-TERM" in report.summary_by_rule
    assert "SEE-JARGON" in report.summary_by_rule


def test_applicability_advisor_handles_exempt_and_required_surfaces() -> None:
    web_adv = advise_when_to_use("Updating our public landing page and signup modal")
    assert web_adv.should_apply is True
    assert web_adv.recommended_profile == "web"

    err_adv = advise_when_to_use("Writing API error messages for failed login")
    assert err_adv.should_apply is True
    assert err_adv.decision == "strict_ste"
    assert err_adv.recommended_profile == "errors"

    legal_adv = advise_when_to_use("Updating Terms of Service and Privacy Policy")
    assert legal_adv.decision == "summary_only"

    fiction_adv = advise_when_to_use("Writing chapter text for a fantasy novel manuscript")
    assert fiction_adv.should_apply is False
    assert fiction_adv.decision == "no"


def test_cli_init_check_when_and_plugin(tmp_path: Path) -> None:
    init_res = runner.invoke(app, ["init", str(tmp_path), "--preset", "storyarch-web"])
    assert init_res.exit_code == 0, init_res.output
    glossary_file = tmp_path / "see-glossary.json"
    assert glossary_file.is_file()
    loaded = load_glossary(search_from=tmp_path)
    assert loaded.project == "storyarch-web"

    good_md = tmp_path / "guide.md"
    good_md.write_text("# Welcome\n\nEnter your 6-digit access key to start.\n", encoding="utf-8")
    check_res = runner.invoke(app, ["check", str(good_md), "--strict", "--json"])
    assert check_res.exit_code == 0, check_res.output
    payload = json.loads(check_res.output)
    assert payload["passed"] is True

    when_res = runner.invoke(app, ["when", "novel fiction dialogue", "--json"])
    assert when_res.exit_code == 0
    assert json.loads(when_res.output)["should_apply"] is False

    # Plugin tool functions + UC installer
    assert see_rules_info("SEE_80_20")["ok"] is True
    assert see_when_to_use("landing page")["should_apply"] is True
    assert see_audit_text("Enter your email address.", profile="web")["passed"] is True
    assert see_audit_path(str(good_md))["passed"] is True
    init_out = see_init_glossary(str(tmp_path / "sub"), preset="default")
    assert init_out["ok"] is True
    plugin_out = install_into_code_puppy(target_dir=tmp_path / "uc_plugins")
    assert plugin_out["installed"] is True
    assert Path(plugin_out["uc_tool_path"]).is_file()
