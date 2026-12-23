# sonarqube-report

A [Claude Code](https://claude.com/claude-code) skill that turns SonarQube results into a report for
people: what was fixed between two scans, what is left, and a reviewed verdict on every security and
blocker issue.

The scripts also work on their own, without Claude. They only read from SonarQube.

## What you get

For each application, written flat into the output folder:

| File | Contents |
|---|---|
| `<id>-sonarqube-report.pdf` | Before and after counts, ratings, quality gate, issues fixed and new, verdicts, what is not covered, next steps |
| `<id>-sonarqube-issues.csv` | Every open issue with file, line, verdict and suggested fix |
| `<id>-sonarqube-fixed.csv` | Every issue fixed since the before state (only with a before state) |

With `--summary NAME`, also `NAME.pdf` across all the given applications.

## Requirements

- Python 3.8+ (standard library only)
- Chrome, Chromium or Edge for the PDF; set `CHROME` if it is in an unusual place
- A SonarQube server and a token that can read the project

## Install

```bash
git clone https://github.com/yswei93/sonarqube-report.git ~/.claude/skills/sonarqube-report
```

Start a new Claude Code session afterwards. Update with
`git -C ~/.claude/skills/sonarqube-report pull`.

## Usage with Claude Code

Ask in plain words, or call `/sonarqube-report`:

> Create the SonarQube report for this project: before is master, after is my fix branch.

Claude follows [SKILL.md](SKILL.md): scan, save the results, review the issues against the code,
build the files and check them.

## Usage without Claude

```bash
S=~/.claude/skills/sonarqube-report/scripts

# 1. After each scan, save its results (SonarQube keeps details only for the latest scan)
python3 $S/snapshot.py orders work/orders-before.json --url http://localhost:9000 --token-file FILE --label "master"
python3 $S/snapshot.py orders work/orders-after.json  --url http://localhost:9000 --token-file FILE --label "fix branch"

# 2. Create the config, then fill in the verdicts it asks for
python3 $S/init_config.py orders work/orders.json --before work/orders-before.json --after work/orders-after.json

# 3. Build
python3 $S/build_report.py --config work/orders.json --out reports --org "Example Corp"
```

See [references/scanning.md](references/scanning.md) for the scans and
[references/config-format.md](references/config-format.md) for the config.

## Security

- Give the token with `--token-file` or `SONAR_TOKEN`. It is never printed or written to a report.
- Saved results, configs and reports describe weaknesses in your applications. Keep them out of this
  repository; it holds only the tool.

## License

[MIT](LICENSE)
