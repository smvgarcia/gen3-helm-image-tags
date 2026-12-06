# Creating image tag notifications

This folder posts a weekly image tag report to a Slack channel. `weekly_slack_report.py` runs the checker from the repository root (`../gen3_helm_images.py`) and posts a summary. On a Linux or macOS machine, schedule it with **cron** (`run_weekly_report.sh`) or as a **Kubernetes CronJob** (`cronjob.yaml`). On Windows, use the Kubernetes CronJob: the cron setup needs bash and cron, which Windows doesn't include.  

>Status: The message logic is covered by the offline test suite, but this feature hasn't yet been run against a live Slack workspace, cron, or Kubernetes. Try --dry-run first, and please open an issue if anything doesn't work.

| File | Purpose |
|---|---|
| `weekly_slack_report.py` | Runs the check and posts the summary to Slack |
| `run_weekly_report.sh` | Entry point for cron |
| `cronjob.yaml` | Kubernetes CronJob, plus storage for the weekly comparison |

## What gets posted

```
gen3-helm image tag report
2026-11-30 · master · 52 charts

✅ No tags at risk of being misread
12 not on main/master · 6 unquoted

Changes since 2026-11-23
• dashboard: tag 2025.04 → 2025.10
• retired-chart: removed

Not on main/master
• access-backend: latest
• ambassador: 1.4.2
  ...
Unquoted tags
• funnel: main-gen3
  ...
```

**Changes since last week** lists tag and repository changes, plus added and removed charts. For charts with a blank tag, it also lists changes to the `appVersion` they fall back to. The previous report's results are kept in a small state file, which is updated only after Slack accepts the post. If a post fails, the next report still compares against the last one people saw. The first report shows "nothing to compare yet". Any successful post counts as "the last report", including a manual test run.

If a tag may be misread by Helm, the status line turns into 🚨 and a "quote these" list appears first. If the check can't run (for example, GitHub is unreachable), a ❌ failure notice is posted instead, so a broken job never looks like a quiet week.

## Step 1: Create a Slack webhook

1. Go to [api.slack.com/apps](https://api.slack.com/apps) → **Create New App** → **From scratch**.
2. Open **Incoming Webhooks**, switch it on, and click **Add New Webhook**. Pick the channel.
3. Copy the webhook URL. **Treat it as a password:** anyone with it can post to the channel. If it leaks, delete the webhook in the same screen and create a new one.

To preview the message without posting anything, run this from the repository root (after installing `requirements.txt`; see `../HOW_TO_USE.md`):

```
python creating_image_tag_notifications/weekly_slack_report.py --dry-run
```

## Step 2, option A: cron

The job runs straight from a clone of this repository, so updating it later is just `git pull`. Machine-specific files (the virtual environment, the webhook secret, the saved state and the log) go in a separate data folder, `~/.gen3-image-report`, so a pull never touches them. On the server, as the user whose crontab will run the report:

```
# 1. Get the code: a clone of this repository in a folder this user owns.
sudo install -d -o "$USER" /opt/gen3-helm-image-tags
git clone https://github.com/smvgarcia/gen3-helm-image-tags.git /opt/gen3-helm-image-tags

# 2. Set up the data folder.
mkdir -p ~/.gen3-image-report && cd ~/.gen3-image-report
python3 -m venv .venv && .venv/bin/pip install --require-hashes -r /opt/gen3-helm-image-tags/requirements-lock.txt
echo 'SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...' > slack.env
chmod 600 slack.env

# 3. Test run: should post to Slack and create state.json.
bash /opt/gen3-helm-image-tags/creating_image_tag_notifications/run_weekly_report.sh
```

Then add this with `crontab -e` (Mondays at 09:00, server time):

```
0 9 * * 1  bash /opt/gen3-helm-image-tags/creating_image_tag_notifications/run_weekly_report.sh >> "$HOME/.gen3-image-report/report.log" 2>&1
```

Both setups install from `requirements-lock.txt` rather than `requirements.txt`. The lock file lists exact versions with their hashes, so an unattended job never picks up a new package release on its own: packages only change when the lock file is updated in this repository.

**Updating:** run `git -C /opt/gen3-helm-image-tags pull`. If `requirements-lock.txt` changed, also rerun the `pip install` line. To have the job do both automatically before every run, add `GEN3_IMAGE_REPORT_AUTO_UPDATE=1` to `slack.env`. It's off by default, because it means whatever is pushed to this repository runs on the server unattended.

To use a different data folder, set `GEN3_IMAGE_REPORT_HOME` in the crontab line.

## Step 2, option B: Kubernetes CronJob

The manifest is `cronjob.yaml` in this folder. It needs Kubernetes 1.27+ for the `timeZone` field (set to `America/Chicago`). Edit the schedule and time zone if needed. Run these from the root of a clone of this repository; everything goes in your current namespace (add `-n <namespace>` to choose another).

```
kubectl create secret generic gen3-image-report-slack \
  --from-literal=SLACK_WEBHOOK_URL='https://hooks.slack.com/services/...'
kubectl create configmap gen3-image-report-scripts \
  --from-file=gen3_helm_images.py \
  --from-file=creating_image_tag_notifications/weekly_slack_report.py \
  --from-file=requirements-lock.txt
kubectl apply -f creating_image_tag_notifications/cronjob.yaml

# Test run now:
kubectl create job --from=cronjob/gen3-image-report gen3-image-report-test
kubectl logs job/gen3-image-report-test
```

The manifest also creates a 1Gi PersistentVolumeClaim (`gen3-image-report-state`) to keep last week's results between runs. It uses the cluster's default StorageClass; add `storageClassName` if your cluster has no default.

The pod uses the stock `python:3.13-slim` image and installs the packages at startup from `requirements-lock.txt`, which pins exact versions and checks each download's hash, so it needs outbound access to PyPI, GitHub and Slack. It runs as a non-root user with a read-only filesystem.

**Updating:** `git pull` your clone, then rerun the `create configmap` command with `--dry-run=client -o yaml | kubectl apply -f -` added at the end. The next run uses the new scripts. The cluster runs whatever commit the ConfigMap was made from, never the latest version automatically.

## Options

`weekly_slack_report.py` accepts `--repo OWNER/NAME` (a fork; default `uc-cdis/gen3-helm`), `--ref BRANCH`, `--local PATH`, `--allow-empty` (never list blank tags under "Not on main/master"; by default they're judged by the version they fall back to), `--state FILE` (enables "changes since"; the cron and Kubernetes setups pass it for you) and `--dry-run` (never writes the state file). Exit code `0` means the report posted; `2` means the check failed to run, Slack rejected the post, or the state file couldn't be saved.

### Reporting on a fork

Add the options to the scheduled command.

- **Cron:** put them at the end of the crontab line, before `>>`. For example: `... run_weekly_report.sh --repo my-org/gen3-helm --ref main >> ...`
- **Kubernetes:** add them after `--state /state/last-report.json` in the `args` of `cronjob.yaml`, then re-apply it.

For a private fork, use `--local` with a clone that's kept up to date. Each report compares only against an earlier report of the same repository and branch, so switching the schedule to a fork starts a fresh comparison.

## Troubleshooting

| Problem | Fix |
|---|---|
| `SLACK_WEBHOOK_URL is not set` | Check `~/.gen3-image-report/slack.env` (cron) or the Secret (Kubernetes). |
| `Slack returned HTTP 404: no_service` | The webhook was deleted or mistyped. Create a new one. |
| `Slack returned HTTP 400: invalid_blocks` | The message broke a Slack limit. Please report it; the script is meant to prevent this. |
| A ❌ notice appeared in Slack | The check couldn't load the charts. The notice includes the error. |
| "First report: nothing to compare yet" every week | The state file isn't being saved. Check the log for `could not save state`. On Kubernetes, check the PVC is `Bound` (`kubectl get pvc`). |
| `Ignoring unreadable state file` in the log | The state file is corrupt. It's replaced automatically after the next successful post. |
| Nothing posted and no notice | Check `~/.gen3-image-report/report.log` (cron), or `kubectl get jobs` and `kubectl logs` (Kubernetes job logs are kept for 7 days). |
