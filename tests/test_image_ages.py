# SPDX-License-Identifier: Apache-2.0
"""Core checks for image_ages. Registry responses are faked; no network."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest
import requests

import gen3_helm_images as g
import image_ages as a

NOW = datetime(2026, 11, 24, tzinfo=timezone.utc)


class Resp:
    def __init__(self, status=200, data=None):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


def fake_get(status=200, data=None, calls=None):
    def get(url, **kw):
        if calls is not None:
            calls.append((url, kw.get("params")))
        return Resp(status, data)
    return get


def test_quay_lookup():
    calls = []
    get = fake_get(data={"tags": [{"start_ts": 1764000000}]}, calls=calls)
    assert a.lookup_pushed("quay.io/cdis/fence", "master", get) == (
        datetime.fromtimestamp(1764000000, tz=timezone.utc), "")
    assert calls == [("https://quay.io/api/v1/repository/cdis/fence/tag/",
                      {"specificTag": "master", "onlyActiveTags": "true"})]


def test_quay_date_without_time_zone_is_utc():
    # Quay's "-0000" makes Python return a date with no time zone, which once
    # crashed the age calculation.
    get = fake_get(data={"tags": [{"last_modified": "Mon, 02 Nov 2026 10:00:00 -0000"}]})
    pushed, _ = a.lookup_pushed("quay.io/cdis/x", "v1", get)
    assert pushed == datetime(2026, 11, 2, 10, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("repository", "url"),
    [("datawire/ambassador", "https://hub.docker.com/v2/repositories/datawire/ambassador/tags/v1"),
     ("nginx", "https://hub.docker.com/v2/repositories/library/nginx/tags/v1")],
)
def test_docker_hub_lookup(repository, url):
    calls = []
    get = fake_get(data={"tag_last_pushed": "2020-05-01T12:00:00Z"}, calls=calls)
    pushed, _ = a.lookup_pushed(repository, "v1", get)
    assert pushed == datetime(2020, 5, 1, 12, tzinfo=timezone.utc)
    assert calls[0][0] == url


def test_failures_become_notes_not_crashes():
    assert a.lookup_pushed("quay.io/cdis/x", "v1", fake_get(404)) == (None, "not found")

    def offline(url, **kw):
        raise requests.ConnectionError("down")
    result = a.lookup_pushed("quay.io/cdis/x", "v1", offline)
    assert result == (None, "lookup failed (ConnectionError)")


@pytest.mark.parametrize(("days", "expected"),
                         [(0, "<1 day"), (59, "59 days"), (60, "2 months"), (730, "2.0 years")])
def test_format_age(days, expected):
    assert a.format_age(NOW - timedelta(days=days), NOW) == expected


def test_blank_tag_is_looked_up_as_app_version(tmp_path, monkeypatch, capsys):
    d = tmp_path / "helm" / "arborist"
    d.mkdir(parents=True)
    (d / "values.yaml").write_text('image:\n  repository: quay.io/cdis/arborist\n  tag: ""\n')
    (d / "Chart.yaml").write_text('appVersion: "master"\n')
    calls = []
    monkeypatch.setattr(a.requests, "get",
                        fake_get(data={"tags": [{"start_ts": NOW.timestamp()}]}, calls=calls))
    assert a.main(["--local", str(tmp_path)]) == 0
    assert calls[0][1]["specificTag"] == "master"
    assert "(empty → `master`)" in capsys.readouterr().out


def test_repo_option_is_passed_through(monkeypatch, capsys):
    seen = {}

    def fake_load(**kw):
        seen.update(kw)
        return {}

    monkeypatch.setattr(a.g, "load_images", fake_load)
    assert a.main(["--repo", "my-org/gen3-helm", "--ref", "dev"]) == 0
    assert (seen["repo"], seen["ref"], seen["local"]) == ("my-org/gen3-helm", "dev", None)


# --- Markdown escaping ------------------------------------------------------------

@pytest.mark.parametrize(
    ("value", "expected"),
    [("master", "`master`"),
     ("a|b", r"`a\|b`"),                 # a bare | would split the table cell
     ("x`y", "`` x`y ``"),               # a longer fence keeps the backtick inside
     ("line1\nline2", "`line1 line2`")],  # a line break would end the table row
)
def test_values_are_safe_inside_code(value, expected):
    assert a._md_code(value) == expected


def test_chart_names_and_notes_are_escaped():
    assert a._md_text("x](http://evil)") == r"x\](http://evil)"
    assert a._md_text("<img src=x>") == r"\<img src=x\>"


def test_table_rows_keep_their_columns():
    img = g.ChartImage(chart="c|x", repository="quay.io/a|b", tag="t|`1`", tag_quoted=True)
    row = a.build_table({img.label: img}, {}, NOW).splitlines()[2]
    # Unescaped | characters are the column separators: 8 for 7 columns.
    assert len(re.findall(r"(?<!\\)\|", row)) == 8
