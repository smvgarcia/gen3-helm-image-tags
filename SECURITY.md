# Security policy

## Reporting a problem

If you think you've found a security problem in this tool, please report it privately rather than in a public issue: on this repository's **Security** tab, choose **Report a vulnerability**. That opens a private report that only the maintainer can see.

Useful things to include are what you found, how to reproduce it, and what you think the impact is. You'll get a reply as soon as I can manage; this is a small project maintained in spare time.

Bugs that aren't security problems are welcome as regular issues.

## Supported versions

Only the latest commit on `main` gets fixes.

## What the tools trust

The tools read Helm chart files from GitHub or from a folder on disk, and only read them: nothing in those files is run, and archives are never extracted to disk. Downloads and chart files have size limits. The Slack report needs a webhook URL, which should be kept as a secret (see `creating_image_tag_notifications/README.md`).
