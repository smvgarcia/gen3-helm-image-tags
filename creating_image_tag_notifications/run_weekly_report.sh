#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Cron entry point for the weekly gen3-helm image tag report (posts to Slack).
#
# Runs the code straight from a clone of this repository (this file lives in
# its creating_image_tag_notifications/ folder), so updating is `git pull`.
# Everything specific to this machine lives in a data directory outside the
# checkout, so a pull can never touch the secret or the state:
#
#   $GEN3_IMAGE_REPORT_HOME (default: ~/.gen3-image-report)
#     .venv/       python3 -m venv .venv && .venv/bin/pip install --require-hashes -r <repo>/requirements-lock.txt
#     slack.env    SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...  (chmod 600)
#                  Optional: GEN3_IMAGE_REPORT_AUTO_UPDATE=1 (see below)
#     state.json   last report's results, for "changes since"; created automatically
#     report.log   output of each run, if you use the crontab line below
#
# Example crontab line (Mondays 09:00 server time; edit with `crontab -e`):
#   0 9 * * 1  bash /opt/gen3-helm-image-tags/creating_image_tag_notifications/run_weekly_report.sh >> "$HOME/.gen3-image-report/report.log" 2>&1
# Calling it via `bash` means it works even if the file lost its executable bit.
#
# Extra arguments are passed through to weekly_slack_report.py, e.g. to
# preview the message or report on a fork:
#   bash run_weekly_report.sh --dry-run
#   bash run_weekly_report.sh --repo my-org/gen3-helm --ref main
#
# Works with the bash and coreutils on Linux and macOS alike, so it can be
# tried on a laptop before it goes on a server.
set -euo pipefail

# This script's folder (symlinks in the path resolved by pwd -P), and the
# repository root one level up.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
REPO_DIR="$(dirname "$SCRIPT_DIR")"
DATA_DIR="${GEN3_IMAGE_REPORT_HOME:-$HOME/.gen3-image-report}"
# Log lines go to stderr, so stdout carries only the report's own output (e.g.
# the JSON from --dry-run). The crontab line sends both to report.log anyway.
# The date format is spelled out because macOS's date has no -I option.
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >&2; }

if [[ ! -r "$DATA_DIR/slack.env" ]]; then
  log "ERROR: $DATA_DIR/slack.env not found"
  exit 2  # same "error" exit code as the Python scripts
fi
if [[ ! -x "$DATA_DIR/.venv/bin/python" ]]; then
  log "ERROR: no virtual environment at $DATA_DIR/.venv"
  exit 2
fi
# Export every variable in slack.env, so the webhook URL reaches Python
# without ever appearing in the crontab or the repository.
set -a
# shellcheck source=/dev/null
source "$DATA_DIR/slack.env"
set +a

# Optional: pull the latest version of this repository before running. Off by
# default, since it means whatever is pushed to it runs here unattended. A
# failed pull is logged and the run continues with the code already checked out.
if [[ "${GEN3_IMAGE_REPORT_AUTO_UPDATE:-0}" == "1" ]]; then
  if git -C "$REPO_DIR" pull --ff-only --quiet; then
    "$DATA_DIR/.venv/bin/pip" install --quiet --require-hashes -r "$REPO_DIR/requirements-lock.txt"
  else
    log "WARNING: git pull failed; running the current checkout"
  fi
fi

log "Running weekly gen3-helm image report ($REPO_DIR)"
# exec replaces this shell, so the job's exit code is the Python script's.
exec "$DATA_DIR/.venv/bin/python" "$SCRIPT_DIR/weekly_slack_report.py" \
  --state "$DATA_DIR/state.json" "$@"
