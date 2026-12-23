#!/usr/bin/env python3
"""Save the results of a project's latest SonarQube analysis to a JSON file (read-only API calls).

SonarQube keeps issue details only for the latest analysis, so take a snapshot after every scan
that a report must compare against, before the next scan replaces it.

The token is read from --token-file or the SONAR_TOKEN environment variable, and is never printed.

Usage:
  snapshot.py <project-key> <out.json> [--url http://localhost:9000] [--token-file FILE]
              [--branch NAME] [--label "release/1.2 (a1b2c3d)"] [--rewind-to 2026-01-31T12:00:00+0000]

--rewind-to rebuilds an earlier state from the current one: open issues plus those closed since that
time. Use it only when no snapshot of the earlier state was taken (see SKILL.md for its limits).
"""
import argparse, base64, datetime, json, os, sys, urllib.error, urllib.parse, urllib.request
from common import write_json

METRICS = ('ncloc,files,coverage,tests,duplicated_lines_density,security_hotspots,'
           'security_rating,reliability_rating,sqale_rating,sqale_index,software_quality_security_rating,'
           'software_quality_reliability_rating,software_quality_maintainability_rating,'
           'software_quality_maintainability_remediation_effort')
LIMIT = 10000  # the API refuses to page past this many results


class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg); self.code = code


class Api:
    def __init__(self, url, token):
        self.url = url.rstrip('/')
        self.auth = 'Basic ' + base64.b64encode((token + ':').encode()).decode()

    def get(self, path, **params):
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(f'{self.url}/api/{path}?{q}', headers={'Authorization': self.auth})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as x:
            raise ApiError(x.code, f'{path}: HTTP {x.code} {x.read()[:200].decode(errors="replace")}')
        except urllib.error.URLError as x:
            sys.exit(f'Cannot reach {self.url}: {x.reason}')


def fetch_issues(api, base, split=('severities', 'types', 'rules')):
    """All issues matching base, split into smaller queries when there are more than the API can page."""
    first = api.get('issues/search', ps=500, p=1, facets=split[0] if split else None, **base)
    total = first['paging']['total']
    if total <= LIMIT:
        out = list(first['issues'])
        for p in range(2, (total + 499) // 500 + 1):
            out += api.get('issues/search', ps=500, p=p, **base)['issues']
    else:
        if not split:
            sys.exit(f'{total} issues for {base}: too many to read. Narrow the analysis (sonar.exclusions).')
        vals = [v['val'] for f in first['facets'] if f['property'] == split[0] for v in f['values'] if v['count']]
        out = [i for v in vals for i in fetch_issues(api, {**base, split[0]: v}, split[1:])]
    uniq = {i['key']: i for i in out}
    if len(uniq) != total:
        sys.exit(f'Read {len(uniq)} of {total} issues for {base}. Was a scan running? Try again.')
    return list(uniq.values())


def slim(i):
    # Author (an e-mail address) is left out on purpose: the report is about code, not people.
    r = {k: i.get(k) for k in ('key', 'rule', 'severity', 'type', 'line', 'message', 'hash', 'scope', 'effort')}
    r['file'] = i['component'].split(':', 1)[-1] if i['component'] != i['project'] else '(project)'
    r['impacts'] = i.get('impacts') or []
    r['status'] = i.get('issueStatus') or i.get('resolution') or i.get('status')
    return r


def when(s):
    d = datetime.datetime.fromisoformat(s.replace('Z', '+00:00') if not s[-5] in '+-' else s[:-2] + ':' + s[-2:])
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('project'); ap.add_argument('out')
    ap.add_argument('--url', default=os.environ.get('SONAR_HOST_URL', 'http://localhost:9000'))
    ap.add_argument('--token-file'); ap.add_argument('--branch'); ap.add_argument('--rewind-to')
    ap.add_argument('--label', help='what was scanned, e.g. "release/1.2 (a1b2c3d)"')
    a = ap.parse_args()
    token = open(os.path.expanduser(a.token_file)).read().strip() if a.token_file else os.environ.get('SONAR_TOKEN', '')
    if not token:
        sys.exit('No token: pass --token-file FILE or set SONAR_TOKEN')
    api = Api(a.url, token)
    warn = []
    try:
        if not api.get('authentication/validate').get('valid'):
            sys.exit('SonarQube does not accept this token (expired, revoked or for another server)')
        status = api.get('system/status')
        base = {'componentKeys': a.project, 'branch': a.branch}
        raw = fetch_issues(api, {**base, 'resolved': 'false'})
        try:
            muted = fetch_issues(api, {**base, 'issueStatuses': 'ACCEPTED,FALSE_POSITIVE'})
        except ApiError:  # servers before 10.4
            muted = fetch_issues(api, {**base, 'resolutions': 'WONTFIX,FALSE-POSITIVE'})
        mc = api.get('measures/component', component=a.project, branch=a.branch, metricKeys=METRICS)['component']
        measures = {x['metric']: x['value'] for x in mc['measures'] if 'value' in x}
        # These two calls work with an analysis token; the version label needs a token with more rights.
        branches = api.get('project_branches/list', project=a.project)['branches']
        analysed = next((b.get('analysisDate', '') for b in branches if (b['name'] == a.branch if a.branch else b['isMain'])), '')
        gate = api.get('qualitygates/project_status', projectKey=a.project, branch=a.branch)['projectStatus']
    except ApiError as x:
        sys.exit(f'{x}\n(404: wrong project key or branch; 403: the token\'s user cannot browse this project)')
    version = a.label
    if not version and not a.rewind_to:
        try:
            version = api.get('components/show', component=a.project, branch=a.branch)['component'].get('version', '')
        except ApiError:
            print('This token cannot read the version of the analysis: pass --label to record what was scanned (branch and commit)')
    try:
        mode = {s['key']: s.get('value') for s in api.get('settings/values', keys='sonar.multi-quality-mode.enabled')['settings']}
        mode = 'mqr' if mode.get('sonar.multi-quality-mode.enabled') == 'true' else 'standard'
    except ApiError:
        mode = 'mqr' if raw and raw[0].get('impacts') else 'standard'
    hotspots = []
    if float(measures.get('security_hotspots', 0)):
        try:
            p = 1
            while True:
                d = api.get('hotspots/search', project=a.project, branch=a.branch, status='TO_REVIEW', ps=500, p=p)
                hotspots += [{'key': h['key'], 'rule': h.get('ruleKey', ''), 'file': h['component'].split(':', 1)[-1], 'line': h.get('line'),
                              'message': h['message'], 'probability': h['vulnerabilityProbability']} for h in d['hotspots']]
                if p * 500 >= d['paging']['total']: break
                p += 1
        except ApiError:
            warn.append(f'{measures["security_hotspots"]} security hotspots could not be read with this token')

    if a.rewind_to:
        t = when(a.rewind_to)
        later = [i for i in raw if when(i['creationDate']) > t]
        closed = [i for i in fetch_issues(api, {**base, 'resolved': 'true'})
                  if i.get('closeDate') and when(i['closeDate']) > t and when(i['creationDate']) <= t]
        print(f'rewind: {len(raw)} open now, + {len(closed)} closed since, - {len(later)} created since')
        drop = {i['key'] for i in later}
        raw = [i for i in raw if i['key'] not in drop] + closed
        # The current measures, gate and hotspots are not those of the earlier state.
        measures, gate, hotspots, muted = {}, None, [], []
        warn = ['Rebuilt from the current issues, not read at the time; measures of this state are not available']

    rules = {}
    for k in sorted({i['rule'] for i in raw + muted} | {h['rule'] for h in hotspots if h['rule']}):
        try:
            r = api.get('rules/show', key=k)['rule']
            rules[k] = {'name': r['name'], 'lang': r.get('langName', '')}
        except ApiError:
            rules[k] = {'name': k, 'lang': ''}
    write_json(a.out, {
        'project': a.project, 'name': mc.get('name', a.project), 'url': a.url, 'branch': a.branch,
        'server_version': status.get('version', ''), 'mode': mode, 'taken': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
        'analysis_date': a.rewind_to or analysed, 'analysis_version': version or '',
        'rewound': bool(a.rewind_to), 'warnings': warn, 'gate': gate, 'measures': measures, 'rules': rules,
        'issues': [slim(i) for i in raw], 'muted': [slim(i) for i in muted], 'hotspots': hotspots})
    print(f"{a.project}: {len(raw)} open issues, {len(muted)} accepted or false positive, {len(hotspots)} hotspots; "
          f"analysis of {a.rewind_to or analysed} ({version or 'no label'}) -> {a.out}")
    for w in warn: print('  WARNING:', w)


if __name__ == '__main__':
    main()
