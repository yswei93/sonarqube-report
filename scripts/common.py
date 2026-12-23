"""Shared by snapshot.py, init_config.py and build_report.py."""
import json, os, re, sys

QUALITIES = ['SECURITY', 'RELIABILITY', 'MAINTAINABILITY']
QLABEL = {'SECURITY': 'Security', 'RELIABILITY': 'Reliability', 'MAINTAINABILITY': 'Maintainability'}
TYPE2Q = {'VULNERABILITY': 'SECURITY', 'SECURITY_HOTSPOT': 'SECURITY', 'BUG': 'RELIABILITY', 'CODE_SMELL': 'MAINTAINABILITY'}
# The two severity scales SonarQube uses, most severe first. Slot 0..4 is the same position in both.
SEV = {'mqr': ['BLOCKER', 'HIGH', 'MEDIUM', 'LOW', 'INFO'], 'standard': ['BLOCKER', 'CRITICAL', 'MAJOR', 'MINOR', 'INFO']}
STATUS = {
    'confirmed': ('Needs fixing', 'a real problem in this application'),
    'in_triage': ('Under review', 'not yet confirmed either way'),
    'low_risk': ('Low risk', 'a real finding, but with little or no impact in this application'),
    'false_positive': ('False positive', 'the rule matched, but the problem is not there'),
}


def read_json(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def write_json(p, d):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(d, f, indent=1, ensure_ascii=False)


def minutes(s):
    """SonarQube effort ('1d2h30min') in minutes; a SonarQube day is 8 hours."""
    return sum(int(n) * {'d': 480, 'h': 60, 'min': 1}[u] for n, u in re.findall(r'(\d+)(d|h|min)', s or ''))


def classify(i, mode):
    """(severity slot, qualities) of an issue on the scale of the given mode."""
    imp = i.get('impacts') or []
    if mode == 'mqr' and imp:
        return min(SEV['mqr'].index(x['severity']) for x in imp), [q for q in QUALITIES if any(x['softwareQuality'] == q for x in imp)]
    return SEV['standard'].index(i.get('severity') or 'INFO'), [TYPE2Q.get(i.get('type'), 'MAINTAINABILITY')]


def load_snapshot(path, mode=None):
    s = read_json(path)
    s['use_mode'] = mode or s['mode']
    for i in s['issues']:
        i['sev'], i['q'] = classify(i, s['use_mode'])
        i['must'] = 'SECURITY' in i['q'] or i['sev'] == 0
    return s


def where(i):
    return i['file'] + (f":{i['line']}" if i.get('line') else '')


def verdict(cfg, i):
    """The review verdict for an issue: its own entry in "issues" first, then its rule's in "rules"."""
    iss = cfg.get('issues', {})
    v = iss.get(i['key']) or iss.get(where(i)) or cfg.get('rules', {}).get(i['rule'])
    if v and v.get('status') not in STATUS:
        sys.exit(f"{cfg['id']}: unknown status {v.get('status')!r} for {i['rule']}; use one of {list(STATUS)}")
    return v


def is_todo(v):
    return not v or not v.get('why') or v['why'].startswith('TODO')
