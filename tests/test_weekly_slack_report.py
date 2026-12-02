# SPDX-License-Identifier: Apache-2.0
"""Core checks for the Slack report. Slack is faked; no network."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest
import requests

import weekly_slack_report as r
from conftest import ROOT
from gen3_helm_images import ChartImage

WEBHOOK = "https://hooks.slack.com/services/T000/B000/SECRET"


def section_texts(payload):
    return [b["text"]["text"] for b in payload["blocks"] if b["type"] == "section"]


def test_runs_from_any_directory(tmp_path):
    # The script imports the checker from the repository root, one folder up.
    script = ROOT / "creating_image_tag_notifications" / "weekly_slack_report.py"
    result = subprocess.run([sys.executable, str(script), "--help"],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_report_sections_and_escaping():
    images = {"dash": ChartImage("dash", "r", "2025.10", tag_quoted=False, tag_ambiguous=True),
              "x": ChartImage("x", "r", "<!channel>", tag_quoted=True)}
    payload = r.build_report(images, source="master")
    status, ambiguous, non_default, unquoted = section_texts(payload)
    assert ":rotating_light: 1 tag(s) may be misread" in status
    assert "`dash`: `2025.10`" in ambiguous
    assert "<!channel>" not in non_default and "&lt;!channel&gt;" in non_default  # no pings


def test_components_listed_by_label():
    images = {"etl/tube": ChartImage("etl", "r", "master", tag_quoted=True, component="tube"),
              "etl/spark": ChartImage("etl", "r", "v2", tag_quoted=True, component="spark")}
    payload = r.build_report(images, source="master")
    _, non_default = section_texts(payload)
    assert "`etl/spark`: `v2`" in non_default and "etl/tube" not in non_default
    context = payload["blocks"][1]["elements"][0]["text"]
    assert context.endswith("· 1 charts")  # charts, not image rows


def test_long_lists_stay_within_slack_limit():
    images = {f"c{n:03}": ChartImage(f"c{n:03}", "r", "v" * 40, tag_quoted=True)
              for n in range(200)}
    texts = section_texts(r.build_report(images, source="master"))
    assert all(len(t) <= r.SECTION_LIMIT for t in texts)
    assert texts[1].endswith("_…list truncated_")


def test_long_failure_message_keeps_code_block_closed():
    text = section_texts(r.build_failure("x" * 10_000, source="master"))[0]
    assert len(text) <= r.SECTION_LIMIT and text.endswith(" …```")


def test_webhook_url_never_appears_in_errors(monkeypatch):
    def offline(url, **kw):
        raise requests.ConnectionError(f"failed: {url}")

    monkeypatch.setattr(r.requests, "post", offline)
    with pytest.raises(RuntimeError) as exc:
        r.post_to_slack(WEBHOOK, {})
    assert "SECRET" not in str(exc.value) and exc.value.__suppress_context__


def entry(tag, app=None):
    return {"repository": "r", "tag": tag, "app_version": app}


def test_change_detection():
    old = {"dash": entry("2025.04"), "gone": entry("v1"), "arb": entry("", "master"),
           "legacy": {"repository": "r", "tag": ""}}  # saved before app_version existed
    new = {"dash": entry("2025.10"), "fresh": entry("", "master"), "arb": entry("", "1.2"),
           "legacy": entry("", "master")}
    assert [r._change_line(c) for c in r.diff_snapshots(old, new)] == [
        "• `arb`: appVersion `master` → `1.2`",
        "• `dash`: tag `2025.04` → `2025.10`",
        "• `fresh`: added, tag (empty → `master`)",
        "• `gone`: removed",
    ]


def set_tag(repo, tag):
    (repo / "helm" / "dash" / "values.yaml").write_text(
        f'image:\n  repository: r\n  tag: "{tag}"\n')


@pytest.fixture
def repo(tmp_path, monkeypatch):
    d = tmp_path / "helm" / "dash"
    d.mkdir(parents=True)
    (d / "values.yaml").write_text('image:\n  repository: r\n  tag: "2025.04"\n')
    monkeypatch.setenv("SLACK_WEBHOOK_URL", WEBHOOK)
    return tmp_path


def test_state_tracks_changes_and_is_saved_only_after_posting(repo, tmp_path, monkeypatch):
    posts, state = [], tmp_path / "state.json"
    monkeypatch.setattr(r, "post_to_slack", lambda url, payload: posts.append(payload))
    args = ["--local", str(repo), "--state", str(state)]

    assert r.main(args) == r.EXIT_OK and "First report" in json.dumps(posts[-1])
    set_tag(repo, "2025.10")
    assert r.main(args) == r.EXIT_OK
    assert "tag `2025.04` → `2025.10`" in json.dumps(posts[-1], ensure_ascii=False)

    # A failed post must not advance the state.
    def rejected(url, payload):
        raise RuntimeError("Slack returned HTTP 500")
    monkeypatch.setattr(r, "post_to_slack", rejected)
    set_tag(repo, "2026.01")
    assert r.main(args) == r.EXIT_ERROR
    assert json.loads(state.read_text())["charts"]["dash"]["tag"] == "2025.10"


def test_dry_run_never_posts_or_writes_state(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SLACK_WEBHOOK_URL")
    monkeypatch.setattr(r, "post_to_slack", lambda *a: pytest.fail("posted on --dry-run"))
    state = tmp_path / "state.json"
    assert r.main(["--local", str(repo), "--state", str(state), "--dry-run"]) == r.EXIT_OK
    assert "blocks" in json.loads(capsys.readouterr().out) and not state.exists()


def test_failure_notice_when_check_cannot_run(tmp_path, monkeypatch):
    posts = []
    monkeypatch.setenv("SLACK_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setattr(r, "post_to_slack", lambda url, payload: posts.append(payload))
    assert r.main(["--local", str(tmp_path)]) == r.EXIT_ERROR
    assert posts[0]["text"].startswith(":x:")


# --- --repo: forks ------------------------------------------------------------

@pytest.mark.parametrize(
    ("repo", "ref", "expected"),
    [("uc-cdis/gen3-helm", "master", "master"),        # unchanged, so old state still compares
     ("my-org/gen3-helm", "master", "my-org/gen3-helm@master")],
)
def test_report_source_names_forks(repo, ref, expected):
    assert r.report_source(repo=repo, ref=ref, local=None) == expected


def test_fork_report_links_to_the_fork():
    images = {"fence": ChartImage("fence", "r", "master", tag_quoted=True)}
    payload = r.build_report(images, source="my-org/gen3-helm@dev",
                             repo="my-org/gen3-helm", ref="dev")
    context = payload["blocks"][1]["elements"][0]["text"]
    assert "<https://github.com/my-org/gen3-helm/tree/dev/helm|my-org/gen3-helm@dev>" in context


def test_fork_is_never_compared_with_the_official_charts():
    official = {"version": r.STATE_VERSION, "date": "2026-11-23", "source": "master",
                "charts": {"fence": entry("master")}}
    fork = {"source": "my-org/gen3-helm@master", "charts": {"fence": entry("v9")}}
    text = r.changes_section(official, fork)["text"]["text"]
    assert "Previous report covered `master`, so no comparison." in text



@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_cron_wrapper_dry_run_prints_only_the_report(repo, tmp_path):
    # A data folder whose ".venv/bin/python" launches the Python running these
    # tests, so nothing is installed. A launcher script rather than a symlink:
    # Python decides whether it's in a virtualenv from the path it was started
    # by, so a symlink would lose the active venv (and its packages).
    data = tmp_path / "data"
    (data / ".venv" / "bin").mkdir(parents=True)
    launcher = data / ".venv" / "bin" / "python"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    launcher.chmod(0o755)
    (data / "slack.env").write_text(f"SLACK_WEBHOOK_URL={WEBHOOK}\n")
    wrapper = ROOT / "creating_image_tag_notifications" / "run_weekly_report.sh"
    env = {**os.environ, "GEN3_IMAGE_REPORT_HOME": str(data)}
    result = subprocess.run(["bash", str(wrapper), "--local", str(repo), "--dry-run"],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "blocks" in json.loads(result.stdout)          # stdout is clean JSON
    assert "Running weekly gen3-helm image report" in result.stderr
    assert not (data / "state.json").exists()            # --dry-run never writes state
