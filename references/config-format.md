# Config format

One JSON file per application, created by `init_config.py`. Paths are relative to the config file.

| Field | Meaning |
|---|---|
| `id` | File name prefix of the outputs |
| `title`, `group`, `artifact`, `repo` | Shown at the top; empty ones are left out |
| `before_label`, `after_label` | Short column headings, e.g. `Production`, `Fixed` |
| `before_src`, `after_src` | Branch and commit of each state. Default: the snapshot's `--label` |
| `snapshots` | `after` (required) and `before` (optional) |
| `rules` | Verdict per rule: `{"java:S2077": {"status", "why", "fix", "reviewed"}}` |
| `issues` | Verdict for single issues, overriding the rule. The key is `path/to/File.java:123` or the SonarQube issue key. The issue key survives when lines move |
| `measures` | Optional `{"before": {...}, "after": {...}}` of SonarQube metric values, for a rebuilt state that has none, e.g. `{"before": {"ncloc": "120000", "security_rating": "4.0"}}`. Only values recorded at the time |
| `highlights` | Optional sentences shown on the first page: the one to three findings the reader must not miss |
| `extra_findings` | Real problems seen during the review that SonarQube has no issue for: `[{"title", "where": ["path/File.java:12"], "why", "fix"}]`. They get their own section, and count as "needs fixing" but not as SonarQube issues |
| `steps` | `[{"ref": "c7d8e9f", "what": "Upgraded Struts to 6"}]`, shown when there is a before state |
| `testing`, `not_covered` | Lists of sentences |
| `follow_ups` | `[["Item", "What to do"]]` |

`status` is `confirmed`, `low_risk`, `false_positive` or `in_triage`. `fix` is optional.

`reviewed` is how many security or blocker issues of the rule the verdict was based on. `init_config.py` sets it. When a later scan has more, the scripts report it: look at the new ones, then raise the number.

A verdict is required for security and blocker issues. Other rules may have one too; add them to `rules` by hand.
