# gen3-helm image tags

A small tool for checking which container image tags the charts in [uc-cdis/gen3-helm](https://github.com/uc-cdis/gen3-helm), or any fork of it, deploy. It isn't part of gen3-helm and isn't maintained by the Gen3 team.

Each gen3-helm chart says which image its service runs, as an image **repository** and a **tag** in `values.yaml`. Most charts follow the default branch (`main` or `master`), but some are pinned to a release or a feature branch. And an unquoted tag can be silently changed by Helm: `2025.10` is deployed as `2025.1`. This tool finds both kinds of chart automatically, so nobody has to open each file by hand.

## Quick start

You need Python 3.10+. You don't need a copy of the charts: by default, the tool downloads them from GitHub (see [Checking a fork](#checking-a-fork) for other repositories).

```
git clone https://github.com/smvgarcia/gen3-helm-image-tags.git
cd gen3-helm-image-tags
python -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python gen3_helm_images.py
```

For a step-by-step walkthrough, including how to read the output, see [`HOW_TO_USE.md`](HOW_TO_USE.md).

## What's in this repository

| File or folder | Purpose |
|---|---|
| `gen3_helm_images.py` | **The checker.** Lists every chart's image and flags tags that are off main/master or may be misread. The other tools build on it. |
| `image_ages.py` | The same list as a Markdown table, plus when each image tag was last pushed to its registry and how long ago. |
| `HOW_TO_USE.md` | Step-by-step guide to running the checker. |
| `example_outputs/` | Example outputs from the `gen3_helm_images.py` and the `image_ages.py`. |
| `creating_image_tag_notifications/` | Optional: post a weekly summary to Slack, scheduled with cron or a Kubernetes CronJob. See [its README](creating_image_tag_notifications/README.md). |
| `tests/` | Tests for the tools. |
| `requirements.txt` / `requirements-dev.txt` | Packages needed to run the tools / to also run the tests. |
| `requirements-lock.txt` | Exact package versions with hashes, used by the scheduled Slack report. |
| `SECURITY.md` | How to report a security problem privately. |

## Checking a fork

By default, the tools check `uc-cdis/gen3-helm`, which is the Gen3 Helm repo. To check a fork instead:

- **A public fork on GitHub:** name it with `--repo`, and its branch with `--ref` if that isn't `master`:
  ```
  python gen3_helm_images.py --repo my-org/gen3-helm --ref main
  ```
- **A private fork, or one hosted outside GitHub:** clone it, then point `--local` at the clone:
  ```
  python gen3_helm_images.py --local ../my-gen3-helm
  ```

The same options work for `image_ages.py` and the Slack report. A fork needs the same layout as gen3-helm, with each chart in `helm/<chart>/`.

## How the checker works

1. **Gets the charts.** It downloads them from GitHub in one request (`uc-cdis/gen3-helm`, or a fork with `--repo`), or reads a local copy (`--local`).
2. **Reads each chart's settings.** For every chart, it pulls `image.repository` and `image.tag` from `values.yaml`, plus `appVersion` from `Chart.yaml` (this is what a blank tag (`tag: ""`) falls back to). Charts made of several images nest one block per image under `image:` (for example etl's `image.tube` and `image.spark`); each is reported as its own row, named `etl/tube`, `etl/spark`.
3. **Flags exceptions.** It lists every chart whose deployed tag isn't exactly `main` or `master`. For a blank tag, that's the chart's `appVersion`.
4. **Checks quoting.** It notes whether each tag is quoted, and warns if an unquoted tag may be misread by Helm. The check errs on the side of warning, since quoting is always safe.
5. **Reports.** It prints a table of all charts followed by the flagged list, or JSON output for use by other tools.

Example outputs can be found in the `example_outputs` folder.  

### Options

| Option | Effect |
|---|---|
| `--allow-empty` | Treats every blank tag as acceptable, whatever it falls back to |
| `--include-missing` | Also flags charts with no image tag at all |
| `--repo OWNER/NAME` | Downloads a different public GitHub repository, such as a fork (default `uc-cdis/gen3-helm`) |
| `--ref BRANCH` | Downloads a different branch, tag or commit (default `master`) |
| `--local PATH` | Reads a copy on disk instead of downloading; can't be combined with `--repo` or `--ref` |
| `--json` | Machine-readable output |
| `--check` | Exits with code 1 if any tag may be misread by Helm, for use in CI |
| `--check unquoted` | Stricter: exits with code 1 if any tag is unquoted |

### Exit codes

For `gen3_helm_images.py`: `0` success, `1` `--check` found problem tags, `2` error (bad arguments, download failure, no charts found). `image_ages.py` exits `0` once the charts load, and warns about any lookups that failed. The Slack report uses `0` and `2`.

### Limitations

- **Only the `image:` setting is read, one level deep.** Images under other keys aren't checked: helper containers, and umbrella charts that set images for their subcharts (for example gen3's `frontend-framework.image`, observability's `lgtm.*.image` and vectis-overlays' per-service keys). These charts show as having no tag. Reading them is a possible future opt-in flag.
- **Nested images don't fall back to `appVersion`.** A blank tag in a nested block (such as `image.tube.tag: ""`) is reported as having nothing to deploy, because etl's templates use that tag with no `default`.
- **Tags are reported exactly as written.** For unquoted tags that may be misread, the checker shows a warning rather than the value Helm would deploy.
- **Blank tags assume the standard template.** The `appVersion` fallback assumes the chart's template uses `.Values.image.tag | default .Chart.AppVersion`, as every blank-tag gen3 chart did as of November 2026.
- **A missing or null tag isn't treated like a blank one.** Helm's `default` treats `tag: ""`, `tag:` (null) and a missing `tag` key the same way: all three fall back to `appVersion`. This tool only resolves `tag: ""`. A chart with an `image:` block but no tag, or a null one, is shown as having no tag, and isn't flagged unless you use `--include-missing`. No gen3-helm chart was in that situation as of November 2026.
- **`appVersion` itself isn't checked for quoting.** Helm recommends quoting it, since an unquoted `1.10` can become `1.1`. That's best enforced in gen3-helm's own chart linting, with a chart-testing schema that requires `appVersion` to be a string.
- **Read-only.** None of the tools change any files.
- **Notifications have only been tested offline.** The message logic is covered by the offline test suite, but the [notifications feature](https://github.com/smvgarcia/gen3-helm-image-tags/tree/main/creating_image_tag_notifications] hasn't yet been run against a live Slack workspace, cron, or Kubernetes. Try `--dry-run` first, and please open an issue if anything doesn't work.

## Using it in CI

`--check` is designed for CI. Because the checker can read any checkout with `--local`, a workflow in gen3-helm (or a fork) could check out this repository alongside its own code and run:

```
python gen3_helm_images.py --local path/to/gen3-helm --check
```

The `--json` output includes each flagged tag's file line (`tag_line`), so a workflow can point its errors at the right line.

## Development

```
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The tests don't use the internet. They cover the parts that have actually broken during development, or that are easy to break: tags that YAML or Helm would misread, blank-tag resolution, choosing a fork with `--repo`, registry date formats, Slack message limits, keeping the webhook URL out of logs, and only saving the weekly state after a successful post.

Each script starts with design notes for maintainers, covering why it's built the way it is and which names other files depend on.  

## How this was built

This tool was built with AI assistance (Claude) under my direction. I'm not a programmer: the code was written by the AI, and I haven't reviewed it line by line. I defined what the tool should do, tested that it works as intended, and carefully reviewed all documentation and user-facing text.  

This tool isn't part of [`gen3-helm`](https://github.com/uc-cdis/gen3-helm/tree/master), so it isn't covered by the Gen3 team's security review. I had Claude review and harden it: size limits on downloads to guard against resource exhaustion attacks, a lock file that pins exact package versions and verifies their hashes for the scheduled Slack report, Markdown escaping in the image ages table, Dependabot, CI tests, and a SECURITY.md. The code still hasn't had an independent security review.

If you find a bug or something that looks wrong in the code, please open an issue.   

## License

Licensed under the [Apache License, Version 2.0](LICENSE). You're free to use, modify and share it, including in your own projects, as long as you keep the license and copyright notices.

Copyright 2026 smvgarcia.
