---
name: sonarqube-report
description: Produce a SonarQube code report for people to read - a PDF per application with the before and after issue counts, ratings, quality gate, a reviewed verdict on every security and blocker issue, and what is left, plus a CSV of all issues for developers and an optional summary PDF across apps. Also covers running the scans that feed it (baseline first, then the fixed branch). Use this whenever the user asks for a SonarQube or Sonar report, a static analysis / SAST / code quality / code scan report, wants to export or share SonarQube results as a PDF or CSV, compare two SonarQube scans, or document which Sonar issues were fixed and which are false positives, even if they only say "scan report" about a project that uses SonarQube. For vulnerable libraries (CVEs, SBOM) use sbom-report instead.
---

# SonarQube report

Writes, flat into one output folder, per application:

| File | For |
|---|---|
| `<id>-sonarqube-report.pdf` | Managers and reviewers: summary, what changed, security and blocker issues with a verdict, all rules, what is not covered |
| `<id>-sonarqube-issues.csv` | Developers: every open issue with file, line, verdict and suggested fix |
| `<id>-sonarqube-fixed.csv` | Evidence: every issue fixed since the before state, with its file and line in the old code. Only with a before state |

and, for several apps, one summary PDF.

SonarQube already shows the counts on its dashboard. What the report adds is a verdict: which findings are real in this application, which are noise, and why. Spend the effort there.

## Requirements

Python 3.8+ (standard library only), Chrome, Chromium or Edge for the PDF (set `CHROME` if it is in an unusual place), and a SonarQube server with a token. Call the scripts by their absolute path in this skill's folder.

**The token.** Use the one the user names. If none is known, ask the user to create one (My Account > Security; a Global Analysis token both scans and reads) and to save it to a file themselves, so it never passes through the chat. Hand it to the scripts with `--token-file`, or to a scanner through the `SONAR_TOKEN` environment variable. Never print it, put it on a command line (`-Dsonar.token=...` shows in process lists and logs) or write it into the config or report.

## Workflow

### 1. Agree what is compared

Take these from the conversation, or ask:
- **After**: the branch and commit to report on. This alone is enough for a single-state report.
- **Before** (optional): the starting point, usually what is in production.
- The output folder, and a work folder for the snapshots and config. Keep the work folder: the next report reuses its verdicts. If the user already has report folders, follow their layout.

Check whether the server already holds the right scans before running new ones. A dashboard result can be older than the branch: compare the analysis date with the last commit, and tell the user if the code has moved on.

### 2. Scan, and take a snapshot after each scan

SonarQube keeps issue details only for the latest analysis of a project. So the order matters:

1. Scan **before**, then snapshot it.
2. Scan **after** under the same project key, then snapshot it. The same key lets SonarQube track each issue across the two scans.

Reading `references/scanning.md` first saves time: it has the Maven and `sonar-scanner` commands and the common failures (old Java projects, waiting for the server to finish).

```
python3 scripts/snapshot.py <project-key> <work>/snapshots/<id>-before.json --url <server> --token-file <file> --label "master (a1b2c3d)"
python3 scripts/snapshot.py <project-key> <work>/snapshots/<id>-after.json  --url <server> --token-file <file> --label "cve-fixes (e4f5a6b)"
```

**No snapshot of the before state, but it was scanned earlier under the same key?** `--rewind-to <time just after that scan>` rebuilds it from the issues closed since. Check the rebuilt total against a number recorded at the time if there is one. It is less exact: SonarQube deletes closed issues after about 30 days, may date a new issue by the commit of its line (so a new issue can look old), and gives no measures for that state. Rescanning is better when the old code still builds.

### 3. Create the config and review

```
python3 scripts/init_config.py <id> <work>/<id>.json --after <after.json> [--before <before.json>]
```

It writes the config (format: `references/config-format.md`) and prints a worklist: every rule with security or blocker issues, and where they are. For each, open the code and decide:

| Status | When |
|---|---|
| `confirmed` | A real problem in this application. Say what can go wrong and give the `fix`. |
| `low_risk` | True, but with little or no effect here. Say why. |
| `false_positive` | The rule matched, but the problem is not there. Say what makes it safe. |
| `in_triage` | Not settled yet. |

How to review well:
- A rule often mixes real and harmless cases. Give the rule the common verdict and override the exceptions by location in `issues`. For rules like dynamic SQL or hard-coded credentials, open **every** location, because one real case among ten harmless ones is the finding that matters.
- For a rule with hundreds of hits (such as `printStackTrace`), check a sample from different packages and say so in the reason: "checked 15 of 331".
- Trace where the value comes from. SQL built from a constant is safe; SQL built from a request parameter is not. The Community Build does not follow data across methods, so do that part yourself.
- Never write a hard-coded password or key into the reason. Give its location and length.
- Do not mark something `false_positive` or `low_risk` to make the numbers look better. A wrong "safe" is worse than an honest "under review".

The reasons are read by people who do not know the code: one or two plain sentences naming the class or setting that decides it.

SonarQube misses some problems, for example SQL built with a StringBuffer. When a rule matches a pattern in one place, search the code for the same pattern elsewhere. Put real problems it did not flag in `extra_findings`; otherwise the app shows "0 to fix" when it is not clean.

Put the one to three findings that matter most in `highlights`, so they are on the first page.

Then fill in `steps`, `testing`, `not_covered` and `follow_ups` from work that was really done. Leave a list empty rather than guess.

### 4. Build

```
python3 scripts/build_report.py --config <work>/<id>.json [--config <id2>.json ...] --out <folder> [--org "Company"] [--summary <file-name>]
```

It prints what is still open: rules not reviewed, issues added since a review, overrides that match nothing. A report with unreviewed rules is marked **Draft** on its first page. Settle the points and rebuild, or tell the user it is a draft and what is missing.

Open the PDF and look at every page before handing it over. Check that the totals match the SonarQube dashboard.

### 5. Report back

Give the files, the before and after counts, how many issues are confirmed and the most important ones, and what was not covered. Mention these when they apply, because readers get them wrong:
- **A passed quality gate can mean little.** The default gate checks only new code, so a first scan passes whatever the code is like. "New" means since the previous scanned version, so rescanning after a small follow-up commit can turn a failed gate into a passed one. The report says so when the gate did not compare with the before state; if an earlier scan of the same work failed, add that to `highlights` yourself.
- **SonarQube does not check libraries** for known vulnerabilities (paid add-on aside). That is what the `sbom-report` skill is for.
- **Bundled third-party files** (CKEditor, jQuery themes) inflate the counts. Suggest excluding them, in both scans, so the comparison stays fair.

## Updating a report

Keep the before snapshot, scan and snapshot the new after state, rerun `init_config.py` (it keeps the verdicts and lists rules that gained issues), review those and rebuild.

This skill only reads from SonarQube. Changing issue statuses there, or deleting a project, is the user's decision.
