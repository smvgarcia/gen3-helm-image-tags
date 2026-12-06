# SPDX-License-Identifier: Apache-2.0
"""Core checks for gen3_helm_images: one test per real risk, no network."""

from __future__ import annotations

import io
import json
import tarfile

import pytest
import requests

import gen3_helm_images as m
from gen3_helm_images import ChartImage


def parse_one(chart, text, chart_yaml=None):
    """parse_images for a chart expected to have exactly one image."""
    [img] = m.parse_images(chart, text, chart_yaml)
    return img


def write_chart(root, chart, values, chart_yaml=None):
    d = root / "helm" / chart
    d.mkdir(parents=True)
    (d / "values.yaml").write_text(values)
    if chart_yaml is not None:
        (d / "Chart.yaml").write_text(chart_yaml)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("image:\n  repository: quay.io/cdis/fence\n  tag: master\n",
      ("quay.io/cdis/fence", "master")),
     ('image:\n  repository: r\n  tag: ""\n', ("r", "")),      # blank, not missing
     ("image:\n  repository: r\n", ("r", None)),              # no tag key
     ("replicas: 1\n", (None, None))],                        # no image block
    ids=["normal", "blank-tag", "no-tag", "no-image"],
)
def test_reads_repository_and_tag(text, expected):
    img = parse_one("c", text)
    assert (img.repository, img.tag) == expected


@pytest.mark.parametrize(
    ("line", "quoted", "ambiguous"),
    [('tag: "master"', True, False),
     ("tag: master", False, False),     # unquoted text is safe
     ('tag: "2025.10"', True, False),   # quoted number is safe
     ("tag: 2025.10", False, True),     # Helm would deploy 2025.1
     ("tag: 1e3", False, True),         # text to PyYAML, a number to Helm's Go parser
     ("tag: 2.15.0-DEV", False, False)],
)
def test_quoting_and_ambiguity(line, quoted, ambiguous):
    img = parse_one("c", f"image:\n  {line}\n")
    assert img.tag == line.split(": ", 1)[1].strip('"')  # always kept exactly as written
    assert (img.tag_quoted, img.tag_ambiguous) == (quoted, ambiguous)


def test_invalid_yaml_warns_and_continues(caplog):
    assert parse_one("broken", "image: [oops\n") == ChartImage("broken", None, None)
    assert "broken: invalid YAML" in caplog.text


def test_merge_keys_are_followed():
    text = 'base: &b\n  repository: quay.io/x\n  tag: "v1"\nimage:\n  <<: *b\n  tag: "v2"\n'
    img = parse_one("c", text)
    assert (img.repository, img.tag) == ("quay.io/x", "v2")


def test_app_version_read_as_written():
    img = parse_one("c", 'image:\n  tag: ""\n', "appVersion: 1.10\n")
    assert img.app_version == "1.10"  # not 1.1


def test_blank_tags_judged_by_app_version():
    images = [ChartImage("empty-master", "r", "", app_version="master"),
              ChartImage("empty-pinned", "r", "", app_version="1.2"),
              ChartImage("empty-none", "r", ""),
              ChartImage("tagged", "r", "v9", app_version="master")]
    assert m.non_default_tag_charts(images) == ["empty-pinned", "empty-none", "tagged"]
    allow_empty = m.DEFAULT_BRANCH_TAGS | {""}
    assert m.non_default_tag_charts(images, allowed_tags=allow_empty) == ["tagged"]


# --- Charts with several images (image.<component>) ---------------------------

# Shaped like gen3-helm's helm/etl/values.yaml.
ETL = """image:
  tube:
    repository: quay.io/cdis/tube
    pullPolicy: IfNotPresent
    tag: "master"
  spark:
    repository: quay.io/cdis/gen3-spark
    tag: 2025.10
"""


def test_nested_image_blocks_become_one_row_each():
    tube, spark = m.parse_images("etl", ETL, 'appVersion: "master"\n')  # file order
    assert (tube.label, tube.repository, tube.tag, tube.tag_line) == (
        "etl/tube", "quay.io/cdis/tube", "master", 5)
    # Quoting and ambiguity are checked per component, like any other tag.
    assert (spark.label, spark.tag, spark.tag_quoted, spark.tag_ambiguous) == (
        "etl/spark", "2025.10", False, True)
    # The appVersion fallback doesn't apply to components (see design notes).
    assert tube.app_version is None and spark.app_version is None


def test_direct_tag_wins_over_nested_mappings():
    # A normal block that happens to contain a mapping is still one image.
    img = parse_one("c", "image:\n  repository: r\n  tag: v1\n  extra:\n    tag: x\n")
    assert (img.label, img.tag) == ("c", "v1")


def test_nested_edge_cases():
    text = ('base: &b\n  repository: quay.io/x\n'
            'image:\n  a:\n    <<: *b\n    tag: ""\n'   # merge key, empty tag
            '  b:\n    repository: quay.io/y\n'           # no tag key
            '  pullSecrets: {name: s}\n')                  # not an image block
    a, b = m.parse_images("c", text, 'appVersion: "master"\n')
    assert (a.repository, a.tag, m.effective_tag(a)) == ("quay.io/x", "", None)  # no fallback
    assert (b.label, b.tag) == ("c/b", None)


def test_unreadable_image_block_warns(caplog):
    assert parse_one("c", "image:\n  pullPolicy: Always\n") == ChartImage("c", None, None)
    assert "c: image block has no repository or tag" in caplog.text
    caplog.clear()
    parse_one("c", "image: {}\n")  # empty: nothing to misread, so no warning
    assert caplog.text == ""


def test_components_are_flagged_individually(tmp_path, capsys):
    write_chart(tmp_path, "etl", ETL.replace("2025.10", '"v2"'))
    write_chart(tmp_path, "fence", 'image:\n  repository: r\n  tag: "master"\n')
    assert m.main(["--local", str(tmp_path), "--json"]) == m.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert [i["label"] for i in out["images"]] == ["etl/tube", "etl/spark", "fence"]
    assert out["non_default_tags"] == ["etl/spark"]  # not etl/tube


class FakeResp:
    """Stands in for a streamed requests.Response (used as a context manager)."""

    def __init__(self, body: bytes, headers: dict | None = None):
        self.body, self.headers = body, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]


def test_download_keeps_only_top_level_chart_files(monkeypatch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, text in {"helm/fence/values.yaml": "image: {}\n",
                           "helm/fence/Chart.yaml": "name: fence\n",
                           "helm/fence/charts/sub/values.yaml": "x: 1\n",  # subchart
                           "docs/values.yaml": "x: 1\n"}.items():
            data = text.encode()
            info = tarfile.TarInfo(f"gen3-helm-master/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

    monkeypatch.setattr(m.requests, "get", lambda url, **kw: FakeResp(buf.getvalue()))
    assert list(m.iter_github_charts("master")) == [("fence", "image: {}\n", "name: fence\n")]


@pytest.mark.parametrize(
    ("tag", "check", "expected"),
    [('"main"', ["--check"], m.EXIT_OK),
     ("2025.10", [], m.EXIT_OK),                          # reported, but no --check
     ("2025.10", ["--check"], m.EXIT_CHECK_FAILED),
     ("main", ["--check", "unquoted"], m.EXIT_CHECK_FAILED)],
)
def test_check_exit_codes(tmp_path, capsys, tag, check, expected):
    write_chart(tmp_path, "c", f"image:\n  repository: r\n  tag: {tag}\n")
    assert m.main(["--local", str(tmp_path), *check]) == expected


def test_json_output(tmp_path, capsys):
    write_chart(tmp_path, "arborist", 'image:\n  repository: r\n  tag: ""\n',
                chart_yaml='appVersion: "master"\n')
    assert m.main(["--local", str(tmp_path), "--json"]) == m.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert out["images"] == [{"chart": "arborist", "repository": "r", "tag": "",
                              "tag_quoted": True, "tag_ambiguous": False, "tag_line": 3,
                              "app_version": "master", "component": None,
                              "label": "arborist", "effective_tag": "master"}]
    assert out["non_default_tags"] == []


def test_no_charts_is_an_error(tmp_path, caplog):
    (tmp_path / "helm").mkdir()
    assert m.main(["--local", str(tmp_path)]) == m.EXIT_ERROR
    assert "No helm/<chart>/values.yaml files found" in caplog.text


def test_download_failure_is_an_error(monkeypatch, caplog):
    def fail(url, **kw):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(m.requests, "get", fail)
    assert m.main([]) == m.EXIT_ERROR
    assert "Could not load charts" in caplog.text


# --- --repo: forks ------------------------------------------------------------

def tarball(files, root):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, text in files.items():
            info = tarfile.TarInfo(f"{root}/{path}")
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return buf.getvalue()


def test_repo_option_downloads_that_repository(monkeypatch, capsys):
    calls = []
    body = tarball({"helm/fence/values.yaml": 'image:\n  repository: r\n  tag: "main"\n'},
                   root="my-gen3-helm-dev")  # a fork's archive folder has its own name

    monkeypatch.setattr(m.requests, "get",
                        lambda url, **kw: calls.append(url) or FakeResp(body))
    assert m.main(["--repo", "my-org/my-gen3-helm", "--ref", "dev", "--json"]) == m.EXIT_OK
    assert calls == ["https://codeload.github.com/my-org/my-gen3-helm/tar.gz/dev"]
    assert json.loads(capsys.readouterr().out)["images"][0]["chart"] == "fence"


@pytest.mark.parametrize(
    "args",
    [["--repo", "not-a-repo"], ["--repo", "a/b/c"], ["--repo", "x/y?z"],
     ["--repo", "../.."], ["--repo", "org/.."], ["--repo", "-org/x"], ["--ref", ""],
     ["--local", ".", "--repo", "a/b"], ["--local", ".", "--ref", "dev"]],
    ids=["no-slash", "too-many-parts", "bad-character", "dots", "dot-name",
         "leading-hyphen", "empty-ref", "local+repo", "local+ref"],
)
def test_invalid_source_arguments_are_rejected(args, capsys):
    with pytest.raises(SystemExit) as exc:
        m.parse_args(args)
    assert exc.value.code == m.EXIT_ERROR


@pytest.mark.parametrize("repo", ["uc-cdis/gen3-helm", "my-org/.github", "a1/gen3_helm.v2"])
def test_valid_repo_names_are_accepted(repo):
    assert m.parse_args(["--repo", repo]).repo == repo


def test_missing_repository_explains_the_likely_causes(monkeypatch, caplog):
    def not_found(url, **kw):
        resp = requests.Response()
        resp.status_code, resp.url = 404, url
        resp.raw = io.BytesIO(b"")  # closed on leaving the `with` block
        return resp

    monkeypatch.setattr(m.requests, "get", not_found)
    assert m.main(["--repo", "my-org/nope"]) == m.EXIT_ERROR
    assert "my-org/nope at 'master' wasn't found" in caplog.text
    assert "use --local for a private repository" in caplog.text


# --- Size limits ----------------------------------------------------------------

def test_oversized_download_is_refused(monkeypatch, caplog):
    monkeypatch.setattr(m, "MAX_DOWNLOAD_BYTES", 10)
    monkeypatch.setattr(m.requests, "get", lambda url, **kw: FakeResp(b"x" * 100))
    assert m.main([]) == m.EXIT_ERROR
    assert "over the 10-byte limit" in caplog.text


def test_oversized_content_length_is_refused_before_reading(monkeypatch, caplog):
    monkeypatch.setattr(m, "MAX_DOWNLOAD_BYTES", 10)
    resp = FakeResp(b"", headers={"Content-Length": "999"})
    resp.iter_content = None  # reading the body would fail the test
    monkeypatch.setattr(m.requests, "get", lambda url, **kw: resp)
    assert m.main([]) == m.EXIT_ERROR
    assert "999 bytes" in caplog.text


def test_oversized_chart_file_in_archive_is_refused(monkeypatch, caplog):
    monkeypatch.setattr(m, "MAX_CHART_FILE_BYTES", 10)
    body = tarball({"helm/fence/values.yaml": "x" * 100}, root="gen3-helm-master")
    monkeypatch.setattr(m.requests, "get", lambda url, **kw: FakeResp(body))
    assert m.main([]) == m.EXIT_ERROR
    assert "values.yaml is 100 bytes" in caplog.text


def test_too_many_archive_entries_is_refused(monkeypatch, caplog):
    monkeypatch.setattr(m, "MAX_ARCHIVE_MEMBERS", 3)
    body = tarball({f"docs/{n}.md": "x" for n in range(5)}, root="gen3-helm-master")
    monkeypatch.setattr(m.requests, "get", lambda url, **kw: FakeResp(body))
    assert m.main([]) == m.EXIT_ERROR
    assert "over 3 entries" in caplog.text


def test_oversized_local_chart_file_is_refused(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(m, "MAX_CHART_FILE_BYTES", 10)
    write_chart(tmp_path, "fence", "image:\n  repository: r\n  tag: main\n")
    assert m.main(["--local", str(tmp_path)]) == m.EXIT_ERROR
    assert "over the 10-byte limit" in caplog.text
