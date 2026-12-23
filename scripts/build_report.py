#!/usr/bin/env python3
"""Build the SonarQube report set for one or more applications.

For each config (see references/config-format.md) it writes, flat into --out:
  <id>-sonarqube-report.pdf    the report for people
  <id>-sonarqube-issues.csv    every open issue with its location and verdict, for the developers
  <id>-sonarqube-fixed.csv     every issue fixed since the before state (only with a before state)
and, with --summary, one summary PDF across all the given applications.

Usage:
  build_report.py --config app1.json [--config app2.json ...] --out DIR
                  [--org "Acme"] [--date YYYY-MM-DD] [--summary NAME] [--html-dir DIR]
"""
import argparse, collections, csv, datetime, html, os, pathlib, re, shutil, subprocess, sys, tempfile
from common import QLABEL, QUALITIES, SEV, STATUS, is_todo, load_snapshot, minutes, read_json, verdict, where

e = lambda s: html.escape(str(s))
COL = ['#8e1b1b', '#d1491f', '#d99a00', '#6b7b8c', '#9aa5b1']
MAXLOC = 40  # locations printed per rule; the CSV always has all of them


# ------------------------------------------------------------------ analysis
def match(before, after):
    """Split into (fixed, new). Same issue key first, then rule + file + line content, for baselines kept in another project."""
    ak = {i['key'] for i in after}; bk = {i['key'] for i in before}
    fp = lambda i: (i['rule'], i['file'], i['hash'] or i['message'])
    new = [i for i in after if i['key'] not in bk]
    pool = collections.Counter(fp(i) for i in new)
    fixed = []
    for i in before:
        if i['key'] in ak: continue
        if pool[fp(i)]: pool[fp(i)] -= 1
        else: fixed.append(i)
    left = []
    for i in new:
        if pool[fp(i)]: pool[fp(i)] -= 1; left.append(i)
    return fixed, left


def state(s):
    I = s['issues']
    return {'n': len(I), 'sev': [sum(i['sev'] == k for i in I) for k in range(5)],
            'q': {q: sum(q in i['q'] for i in I) for q in QUALITIES}, 'debt': sum(minutes(i['effort']) for i in I), 'm': s['measures']}


def analyse(path):
    P = read_json(path); base = os.path.dirname(os.path.abspath(path))
    for k in ('steps', 'testing', 'not_covered', 'follow_ups', 'extra_findings'): P.setdefault(k, [])
    A = load_snapshot(os.path.join(base, P['snapshots']['after']))
    B = load_snapshot(os.path.join(base, P['snapshots']['before']), A['use_mode']) if P['snapshots'].get('before') else None
    for s, k in ((A, 'after'), (B, 'before')):
        if s: s['measures'].update(P.get('measures', {}).get(k, {}))
    fixed, new = match(B['issues'], A['issues']) if B else ([], [])
    names = {**(B or A)['rules'], **A['rules']}
    problems = []; rules = {}
    for i in A['issues']:
        i['v'] = v = verdict(P, i)
        if i['must'] and is_todo(v): i['v'] = {'status': 'in_triage', 'why': 'Not reviewed yet.', 'todo': True}
        elif v and is_todo(v): i['v'] = None
        r = rules.setdefault(i['rule'], {'key': i['rule'], 'name': names[i['rule']]['name'], 'lang': names[i['rule']]['lang'], 'I': [], 'q': set(), 'sev': 4})
        r['I'].append(i); r['q'] |= set(i['q']); r['sev'] = min(r['sev'], i['sev'])
    todo = sorted({i['rule'] for i in A['issues'] if (i['v'] or {}).get('todo')})
    if todo: problems.append(f'NOT REVIEWED (fill in "rules" or "issues"): {todo}')
    for rk, v in P.get('rules', {}).items():
        n = sum(i['must'] for i in rules[rk]['I']) if rk in rules else 0
        if not is_todo(v) and n > v.get('reviewed', n): problems.append(f'NEW ISSUES since review: {rk} had {v["reviewed"]}, now {n}')
    ids = {i['key'] for i in A['issues']} | {where(i) for i in A['issues']}
    stale = [k for k in P.get('issues', {}) if k not in ids]
    if stale: problems.append(f'"issues" entries that match nothing (fixed or moved?): {stale}')
    if B and B['server_version'] != A['server_version']:
        problems.append(f'Scanned with different SonarQube versions ({B["server_version"]} and {A["server_version"]}): part of the difference may come from the rules, not the code')
    if B and B['mode'] != A['mode']: problems.append('The severity mode of the server changed between the scans; both are shown on the newer scale')
    order = sorted(rules.values(), key=lambda r: (r['sev'], -len(r['I'])))
    return {'P': P, 'A': A, 'B': B, 'a': state(A), 'b': state(B) if B else None, 'fixed': fixed, 'new': new, 'rules': order, 'names': names,
            'status': collections.Counter(i['v']['status'] for i in A['issues'] if i['v']), 'must': sum(i['must'] for i in A['issues']), 'problems': problems}


# ------------------------------------------------------------------ html helpers
CSS = '''
@page { size: A4; margin: 16mm 14mm; @bottom-left { content: "%s"; font: 7.5pt Helvetica, Arial, sans-serif; color: #888; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font: 7.5pt Helvetica, Arial, sans-serif; color: #888; } }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font: 9pt/1.4 Helvetica, Arial, sans-serif; color: #1d2430; margin: 0; }
h1 { font-size: 18pt; margin: 0 0 2px; color: #0b2545; }
h2 { font-size: 12.5pt; color: #0b2545; border-bottom: 2px solid #0b2545; padding-bottom: 3px; margin: 18px 0 8px; break-after: avoid; }
h3 { font-size: 10pt; margin: 12px 0 5px; color: #0b2545; break-after: avoid; }
.sub { color: #555; font-size: 9.5pt; margin-bottom: 10px; }
table { border-collapse: collapse; width: 100%%; margin: 4px 0 8px; }
th { background: #0b2545; color: #fff; text-align: left; font-weight: 600; padding: 4px 5px; font-size: 8pt; }
td { border-bottom: 1px solid #dde2ea; padding: 3.5px 5px; vertical-align: top; font-size: 8pt; overflow-wrap: anywhere; }
tr { break-inside: avoid; } thead { display: table-header-group; }
tr:nth-child(even) td { background: #f6f8fb; }
.num { text-align: right; white-space: nowrap; }
.meta td { background: none !important; } .meta td:first-child { width: 22%%; color: #555; font-weight: 600; }
.tiles { display: flex; gap: 8px; margin: 10px 0; }
.tile { flex: 1; border: 1px solid #dde2ea; border-radius: 6px; padding: 8px 10px; }
.tile .k { font-size: 7.5pt; color: #666; } .tile .v { font-size: 16pt; font-weight: 700; color: #0b2545; margin-top: 2px; white-space: nowrap; }
.tile .d { font-size: 7.5pt; color: #555; } .good .v { color: #1a7f37; } .bad .v { color: #b42318; }
.sev, .st { display: inline-block; border-radius: 3px; padding: 1px 5px; font-size: 7.5pt; font-weight: 600; white-space: nowrap; }
.sev { min-width: 50px; text-align: center; color: #fff; }
.confirmed { background: #fde2e1; color: #8e1b1b; } .in_triage { background: #fff1cc; color: #7a5300; }
.low_risk { background: #e3ecfa; color: #1f4f96; } .false_positive, .none { background: #eceff3; color: #445; }
.note { background: #f6f8fb; border: 1px solid #dde2ea; border-radius: 4px; padding: 6px 9px; margin: 6px 0; }
.draft { background: #fff1cc; border-color: #d99a00; }
.small { font-size: 7.5pt; color: #555; } .loc { columns: 2; font-size: 7pt; margin: 2px 0 8px; }
.keep { break-after: avoid; } .loc div { break-inside: avoid; overflow-wrap: anywhere; }
ul { margin: 3px 0 6px 16px; padding: 0; } li { margin: 2px 0; }
code { font-family: Menlo, Consolas, monospace; font-size: 7.5pt; }
'''
def sevb(k, mode): return f'<span class="sev" style="background:{COL[k]}">{SEV[mode][k].capitalize()}</span>'
def stb(s): return f'<span class="st {s}">{STATUS[s][0]}</span>' if s else '<span class="st none">Not reviewed</span>'
def table(head, rows):
    """head: 'Name' or ('Name', 'num'|width); rows: lists of ready HTML cells."""
    H = [(h, '') if isinstance(h, str) else h for h in head]
    cls = lambda x: ' class="num"' if x == 'num' else ''
    return ('<table><thead><tr>' + ''.join(f'<th{cls(x)}' + (f' style="width:{x}"' if x.endswith('%') else '') + f'>{h}</th>' for h, x in H) + '</tr></thead><tbody>'
            + ''.join('<tr>' + ''.join(f'<td{cls(H[n][1])}>{c}</td>' for n, c in enumerate(r)) + '</tr>' for r in rows) + '</tbody></table>')
def items(L): return '<ul>' + ''.join(f'<li>{e(t)}</li>' for t in L) + '</ul>'
def arrow(b, a): return f'{b:,} &rarr; {a:,}' if b is not None else f'{a:,}'
def diff(b, a): return '0' if a == b else f'{a - b:+,}'
def dur(m): return f'{m / 480:,.0f} days' if m >= 960 else f'{m / 60:,.0f} h' if m >= 90 else f'{m} min'
def page(title, body): return f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{e(title)}</title><style>{CSS % re.sub(r"[^ -~]|[<>&]", "", title).translate({34: None, 92: None})}</style></head><body>{body}</body></html>'
def date(s): return s[:16].replace('T', ' ') + (' UTC' if s.endswith(('+0000', '+00:00', 'Z')) else '') if s else ''


def rating(m, q):
    v = m.get(f'software_quality_{q.lower()}_rating') or m.get({'SECURITY': 'security_rating', 'RELIABILITY': 'reliability_rating', 'MAINTAINABILITY': 'sqale_rating'}[q])
    return 'ABCDE'[int(float(v)) - 1] if v else '-'


def gate_num(k, v):
    try: x = float(v)
    except (TypeError, ValueError): return '?'
    if k.endswith('_rating'): return 'ABCDE'[int(x) - 1]
    return re.sub(r'\.0$', '', f'{x:,.1f}') + ('%' if 'density' in k or 'coverage' in k else '')


def gate_text(g, B=None, before=''):
    if not g or g['status'] == 'NONE': return 'Not available'
    f = [f"{c['metricKey'].replace('_', ' ')} {gate_num(c['metricKey'], c.get('actualValue'))} (limit {gate_num(c['metricKey'], c.get('errorThreshold'))})" for c in g.get('conditions', []) if c['status'] == 'ERROR']
    new = g.get('conditions') and all(c['metricKey'].startswith('new_') for c in g['conditions'])
    return {'OK': 'Passed', 'ERROR': 'Failed'}.get(g['status'], g['status']) + (': ' + '; '.join(f) if f else '') + ('. It checks only new code, so it says nothing about the issues already in the application.' if new else '') + (gate_base(g, B, before) if new else '')


def gate_base(g, B, before):
    """Warn when the gate's "new code" starts at another scan than the report's before state: it then covers only part of the change."""
    p = g.get('period') or {}
    if not B or not p.get('date'): return ''
    new, old = (datetime.datetime.strptime(d, '%Y-%m-%dT%H:%M:%S%z') for d in (p['date'], B['analysis_date']))
    if new == old or (B['rewound'] and new < old): return ''  # a rebuilt state is dated a little after its scan
    name = f' ({p["parameter"]})' if p.get('mode') == 'PREVIOUS_VERSION' and p.get('parameter') else ''
    return f' Here, new code means changes since the scan of {date(p["date"])}{name}, not since the "{before}" state of this report, so the result covers only part of the change.'


# ------------------------------------------------------------------ app report
def app_html(R, ctx):
    P, A, B, a, b = R['P'], R['A'], R['B'], R['a'], R['b']; mode = A['use_mode']; st = R['status']
    bl, al = e(P.get('before_label', 'Before')), e(P.get('after_label', 'After'))
    bv = lambda f: f(b) if b else None
    n = 0
    def h2(t):
        nonlocal n; n += 1
        return f'<h2>{n}. {t}</h2>'
    o = [f'<h1>{e(P["title"])}: SonarQube code report</h1><div class="sub">Static code analysis, {ctx["date"]}' + ''.join(' &middot; ' + e(x) for x in (ctx['org'], P.get('group')) if x) + '</div>']
    if any('NOT REVIEWED' in p or 'NEW ISSUES' in p for p in R['problems']):
        o.append('<div class="note draft"><b>Draft.</b> Some security or blocker issues have not been reviewed yet, or were found after the last review.</div>')
    src = lambda s, t: e(t or s['analysis_version'] or '-') + f' <span class="small">(analysed {date(s["analysis_date"])})</span>'
    o.append('<table class="meta">' + ''.join(f'<tr><td>{k}</td><td>{v}</td></tr>' for k, v in [
        ('Application', e(P.get('artifact', ''))), ('Repository', e(P.get('repo', ''))), (bl, src(B, P.get('before_src')) if B else ''), (al if B else 'Code analysed', src(A, P.get('after_src'))),
        ('Analysed with', f'SonarQube {e(A["server_version"])}, project <code>{e(A["project"])}</code>')] if v) + '</table>')

    o.append(h2('Summary') + '<div class="tiles">')
    sec, ext, tri = a['q']['SECURITY'], len(P['extra_findings']), st['in_triage']; conf = st['confirmed'] + ext
    o.append(f'<div class="tile"><div class="k">Open issues</div><div class="v">{arrow(bv(lambda x: x["n"]), a["n"])}</div><div class="d">' + (f'{len(R["fixed"]):,} fixed, {len(R["new"]):,} new' if B else 'in the whole code base') + '</div></div>')
    o.append(f'<div class="tile"><div class="k">Security issues</div><div class="v">{arrow(bv(lambda x: x["q"]["SECURITY"]), sec)}</div><div class="d">security rating {rating(a["m"], "SECURITY")}</div></div>')
    o.append(f'<div class="tile"><div class="k">Blocker issues</div><div class="v">{arrow(bv(lambda x: x["sev"][0]), a["sev"][0])}</div><div class="d">the highest severity</div></div>')
    o.append(f'<div class="tile {"bad" if conf else "" if tri else "good"}"><div class="k">Confirmed, needs fixing</div><div class="v">{conf:,}</div><div class="d">{f"{tri:,} still under review" if tri else "after review"}{f"; {ext:,} not flagged by SonarQube" if ext else ""}</div></div></div>')
    if P.get('highlights'): o.append('<div class="note"><b>Most important</b>' + items(P['highlights']) + '</div>')
    if R['must']:
        o.append('<p>' + ('The 1 security or blocker issue was' if R['must'] == 1 else f'All {R["must"]:,} security and blocker issues were') + ' taken for review against the code: ' + ', '.join(f'<b>{sum(1 for i in A["issues"] if i["must"] and i["v"]["status"] == k):,}</b> {STATUS[k][0].lower()}' for k in STATUS if any(i['must'] and i['v']['status'] == k for i in A['issues']))
                 + ('' if a['n'] == R['must'] else '. The other issue is listed by rule only, unless a verdict is shown' if a['n'] - R['must'] == 1 else f'. The other {a["n"] - R["must"]:,} issues are counted and listed by rule, not reviewed one by one unless a verdict is shown') + '.</p>')
    cols = [('Severity', '')] + ([(bl, 'num'), (al, 'num'), ('Change', 'num')] if B else [('Issues', 'num')])
    row = lambda t, x, y: [t] + ([f'{x:,}', f'{y:,}', diff(x, y)] if B else [f'{y:,}'])
    o.append('<h3>By severity</h3>' + table(cols, [row(sevb(k, mode), b['sev'][k] if B else 0, a['sev'][k]) for k in range(5) if a['sev'][k] or (B and b['sev'][k])] + [row('<b>Total</b>', b['n'] if B else 0, a['n'])]))
    cols[0] = ('Area', '')
    o.append('<h3>By area</h3>' + table(cols, [row(QLABEL[q], b['q'][q] if B else 0, a['q'][q]) for q in QUALITIES]))
    if mode == 'mqr': o.append('<div class="small">An issue can count in more than one area, so the areas add up to more than the total. Its severity is the highest one it has in any area.</div>')
    M = [(f'{QLABEL[q]} rating (A best, E worst)', lambda m, q=q: rating(m, q)) for q in QUALITIES]
    num = lambda k, f: (lambda m: f(float(m[k])) if k in m else '-')
    M += [('Lines of code', num('ncloc', lambda v: f'{v:,.0f}')), ('Test coverage', num('coverage', lambda v: f'{v:.1f}%')), ('Duplicated lines', num('duplicated_lines_density', lambda v: f'{v:.1f}%')),
          ('Security hotspots to review', num('security_hotspots', lambda v: f'{v:,.0f}'))]
    rows = [[t] + ([f(b['m'])] if B else []) + [f(a['m'])] for t, f in M] + [['Estimated effort to fix all issues'] + ([dur(b['debt'])] if B else []) + [dur(a['debt'])]]
    o.append('<h3>Ratings and size</h3>' + table(['Measure'] + ([(bl, 'num')] if B else []) + [(al if B else 'Value', 'num')], rows))
    if B and '-' in [r[1] for r in rows]: o.append('<div class="small">"-" = not recorded for that state.</div>')
    o.append(f'<p><b>Quality gate:</b> {e(gate_text(A["gate"], B, P.get("before_label", "Before")))}</p>')

    if B:
        o.append(h2('What changed'))
        if P['steps']: o.append(table([('Commit', '22%'), 'Change'], [[f'<code>{e(s["ref"])}</code>', e(s['what'])] for s in P['steps']]))
        def byrule(L):
            c = collections.defaultdict(list)
            for i in L: c[i['rule']].append(i)
            return sorted(c.items(), key=lambda kv: (min(i['sev'] for i in kv[1]), -len(kv[1])))
        o.append(f'<h3>Issues fixed ({len(R["fixed"]):,})</h3>' + (table([('Severity', '11%'), 'Rule', ('Fixed', 'num'), ('Left', 'num')],
                 [[sevb(min(i['sev'] for i in L), mode), f'{e(R["names"][k]["name"])}<br><code>{e(k)}</code>', f'{len(L):,}', f'{sum(i["rule"] == k for i in A["issues"]):,}'] for k, L in byrule(R['fixed'])]) if R['fixed'] else '<p>None.</p>'))
        o.append(f'<h3>New issues ({len(R["new"]):,})</h3>' + (table([('Severity', '11%'), 'Rule', 'Where'],
                 [[sevb(min(i['sev'] for i in L), mode), f'{e(R["names"][k]["name"])}<br><code>{e(k)}</code>', '<br>'.join(e(where(i)) for i in L[:10]) + (f'<br>and {len(L) - 10} more (see the CSV)' if len(L) > 10 else '')] for k, L in byrule(R['new'])]) if R['new'] else '<p>None.</p>'))

    def review(title, pick, intro):
        RL = [(r, [i for i in r['I'] if pick(i)]) for r in R['rules']]; RL = [(r, L) for r, L in RL if L]
        o.append(h2(title))
        if not RL: o.append('<p>None.</p>'); return
        o.append(f'<p>{intro}</p>')
        for r, L in RL:
            o.append(f'<h3>{sevb(min(i["sev"] for i in L), mode)} {e(r["name"])} ({len(L):,})</h3><div class="small keep"><code>{e(r["key"])}</code> {e(r["lang"])}</div>')
            groups = collections.OrderedDict()
            for i in L: groups.setdefault((i['v']['status'], i['v']['why'], i['v'].get('fix', '')), []).append(i)
            for (s, why, fix), G in sorted(groups.items(), key=lambda g: list(STATUS).index(g[0][0])):
                o.append(f'<div class="keep" style="margin-top:4px">{stb(s)} ' + (f'<b>{len(G):,} of {len(L):,}.</b> ' if len(groups) > 1 else '') + e(why) + (f' <b>Fix:</b> {e(fix)}' if fix else '') + '</div>')
                if len(G) <= MAXLOC: locs = [e(where(i)) for i in G]
                else:
                    top = collections.Counter(i['file'] for i in G).most_common(MAXLOC // 2)
                    locs = [f'{e(f)} ({c})' for f, c in top] + [f'<i>in {len({i["file"] for i in G})} files; all lines are in the CSV</i>']
                o.append('<div class="loc">' + ''.join(f'<div>{x}</div>' for x in locs) + '</div>')
    review('Security issues', lambda i: 'SECURITY' in i['q'], 'Every rule below was matched by SonarQube. The label shows what the review of the code found.')
    review('Blocker issues outside security', lambda i: i['sev'] == 0 and 'SECURITY' not in i['q'], 'The highest severity: SonarQube expects these to cause failures in production.')
    if P['extra_findings']:
        o.append(h2('Found in review, not by SonarQube') + '<p>Problems seen in the code during the review that SonarQube has no issue for. They are not in the issue counts, but they are in "Confirmed, needs fixing".</p>')
        for x in P['extra_findings']:
            o.append(f'<h3>{stb("confirmed")} {e(x["title"])}</h3><div class="keep">{e(x["why"])}' + (f' <b>Fix:</b> {e(x["fix"])}' if x.get('fix') else '') + '</div><div class="loc">' + ''.join(f'<div>{e(w)}</div>' for w in x['where']) + '</div>')
    if A['hotspots'] or float(a['m'].get('security_hotspots', 0)):
        o.append(h2('Security hotspots to review') + '<p>Security-sensitive code that SonarQube asks a person to check. These are not confirmed problems.</p>'
                 + (table([('Priority', '10%'), 'Where', 'What to check'], [[e(h['probability'].capitalize()), e(where(h)), e(h['message'])] for h in A['hotspots']]) if A['hotspots'] else ''))

    o.append(h2('All open issues by rule') + ('<p>No open issues.</p>' if not A['issues'] else table([('Severity', '11%'), 'Rule', ('Area', '15%'), ('Issues', 'num'), ('Effort', 'num'), 'Verdict'],
             [[sevb(r['sev'], mode), f'{e(r["name"])}<br><code>{e(r["key"])}</code>', ', '.join(QLABEL[q] for q in QUALITIES if q in r['q']), f'{len(r["I"]):,}', dur(sum(minutes(i['effort']) for i in r['I'])),
               ' '.join(stb(s) for s in sorted({(i['v'] or {}).get('status') or '' for i in r['I']}))] for r in R['rules']])))
    files = collections.defaultdict(lambda: [0] * 5)
    for i in A['issues']: files[i['file']][i['sev']] += 1
    top = sorted(files.items(), key=lambda kv: (-kv[1][0] - kv[1][1], -sum(kv[1])))[:15]
    if top: o.append('<h3>Files with the most blocker and ' + SEV[mode][1].lower() + ' issues</h3>' + table(['File'] + [(SEV[mode][k].capitalize(), 'num') for k in range(4)] + [('All', 'num')], [[e(f)] + [str(c[k] or '') for k in range(4)] + [f'{sum(c):,}'] for f, c in top]))
    if A['muted']:
        c = collections.Counter((i['rule'], i['status']) for i in A['muted'])
        o.append(f'<h3>Closed by hand in SonarQube ({len(A["muted"]):,})</h3><p>Marked accepted or false positive on the server, so not counted as open above.</p>' + table(['Rule', 'Marked as', ('Issues', 'num')], [[e(R['names'].get(k, {'name': k})['name']), e((s or '').replace('_', ' ').lower()), str(x)] for (k, s), x in c.most_common()]))

    if P['testing']: o.append(h2('Testing done') + items(P['testing']))
    nc = P['not_covered'] + A['warnings'] + ['Known vulnerabilities in third-party libraries: this analysis reads the application code only.']
    o.append(h2('Not covered') + items(nc))
    if P['follow_ups']: o.append(h2('Next steps') + table([('Item', '22%'), 'What'], [[e(k), e(v)] for k, v in P['follow_ups']]))
    meth = [f'SonarQube {A["server_version"]} read the source code and compiled classes; the results were taken from its API on {date(A["taken"])}.']
    if B: meth.append('Issues are matched between the two states by their SonarQube key, or by rule, file and line content when the states are separate projects.')
    if B and B['rewound']: meth.append(f'The "{P.get("before_label", "Before")}" state was rebuilt from the issues open now and those closed since {date(B["analysis_date"])}. Fixed issues have no line number because SonarQube no longer keeps it.')
    if B and B['server_version'] != A['server_version']: meth.append(f'The states were analysed with different SonarQube versions ({B["server_version"]} and {A["server_version"]}), so part of the difference may come from changed rules.')
    meth += ['Verdicts: ' + '; '.join(f'{x} = {y}' for x, y in STATUS.values()) + '.', 'Effort is SonarQube\'s own estimate, in days of 8 hours. Use it to compare, not to plan.',
             *([f'Every open issue with its file, line and verdict is in {P["id"]}-sonarqube-issues.csv.'] if A['issues'] else []),
             *([f'Every fixed issue is in {P["id"]}-sonarqube-fixed.csv' + ('.' if B['rewound'] else f'; its line number is the one in the "{P.get("before_label", "Before")}" code.')] if R['fixed'] else [])]
    o.append('<h2>Method</h2>' + items(meth))
    return page(f'{P["title"]} - SonarQube code report, {ctx["date"]}', ''.join(o))


def summary_html(RS, ctx):
    T = lambda f: sum(f(R) for R in RS); D = ctx['date']; title = (ctx['org'] + ' ' if ctx['org'] else '') + 'SonarQube summary'
    allb = all(R['B'] for R in RS)
    val = lambda R, f: arrow(f(R['b']) if R['b'] else None, f(R['a']))
    tot = lambda f: arrow(T(lambda R: f(R['b'])) if allb else None, T(lambda R: f(R['a'])))
    F = [lambda s: s['n'], lambda s: s['q']['SECURITY'], lambda s: s['sev'][0]]
    ext = T(lambda R: len(R['P']['extra_findings'])); conf, tri = T(lambda R: R['status']['confirmed']) + ext, T(lambda R: R['status']['in_triage'])
    o = [f'<h1>{e(title)}</h1><div class="sub">{len(RS)} applications &middot; {D}</div><div class="tiles">']
    for k, f in zip(('Open issues', 'Security issues', 'Blocker issues'), F): o.append(f'<div class="tile"><div class="k">{k}</div><div class="v">{tot(f)}</div></div>')
    o.append(f'<div class="tile {"bad" if conf else ""}"><div class="k">Confirmed, needs fixing</div><div class="v">{conf:,}</div><div class="d">{tri:,} under review{f"; {ext:,} not flagged by SonarQube" if ext else ""}</div></div></div>')
    o.append('<h2>Per application</h2>' + table(['Application', ('Issues', 'num'), ('Security', 'num'), ('Blocker', 'num'), ('Needs fixing', 'num'), ('Under review', 'num'), ('Ratings S / R / M', 'num')],
             [[f'<b>{e(R["P"]["title"])}</b><br><span class="small">{e(R["P"].get("group", ""))}</span>'] + [val(R, f) for f in F] + [f'{R["status"]["confirmed"] + len(R["P"]["extra_findings"]):,}', f'{R["status"]["in_triage"]:,}', ' / '.join(rating(R['a']['m'], q) for q in QUALITIES)] for R in RS]))
    o.append('<div class="small">Ratings: security, reliability, maintainability; A is best, E worst.' + (' Arrows: before and after.' if any(R['B'] for R in RS) else '') + '</div>')
    c = [(R['P']['title'], r, [i for i in r['I'] if (i['v'] or {}).get('status') == 'confirmed']) for R in RS for r in R['rules']]
    c = sorted([x for x in c if x[2]], key=lambda x: x[1]['sev'])
    if ext:
        o.append('<h2>Found in review, not by SonarQube</h2><p>These are counted under "Needs fixing", but not in the SonarQube issue counts.</p>' + table(['Application', 'Finding', 'Why it matters'], [[e(R['P']['title']), e(x['title']), e(x['why'])] for R in RS for x in R['P']['extra_findings']]))
    o.append('<h2>Confirmed issues to fix</h2>' + (table(['Application', ('Severity', '11%'), 'Rule', ('Issues', 'num'), 'Why it matters'], [[e(t), sevb(min(i['sev'] for i in L), 'mqr' if len({R['A']['use_mode'] for R in RS}) > 1 else RS[0]['A']['use_mode']), e(r['name']), str(len(L)), '<br>'.join(e(w) for w in dict.fromkeys(i['v']['why'] for i in L))] for t, r, L in c]) if c else '<p>None confirmed' + (' so far; some are still under review.' if tri else '.') + '</p>'))
    return page(f'{title}, {D}', ''.join(o))


# ------------------------------------------------------------------ output
def safe(v): return "'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else v  # spreadsheets run cells that start like a formula


def write_fixed_csv(R, path):
    mode = R['A']['use_mode']
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Severity', 'Area', 'Rule', 'Rule name', 'File (before)', 'Line (before)', 'Message', 'Issue key'])
        for i in sorted(R['fixed'], key=lambda i: (i['sev'], i['rule'], i['file'], i['line'] or 0)):
            w.writerow([safe(x) for x in (SEV[mode][i['sev']].capitalize(), ', '.join(QLABEL[q] for q in i['q']), i['rule'], R['names'][i['rule']]['name'], i['file'], i['line'] or '', i['message'], i['key'])])


def write_csv(R, path):
    new = {i['key'] for i in R['new']}; mode = R['A']['use_mode']
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Severity', 'Area', 'Rule', 'Rule name', 'File', 'Line', 'Message', 'Effort (min)', 'New', 'Verdict', 'Reason', 'Fix', 'Issue key'])
        for i in sorted(R['A']['issues'], key=lambda i: (i['sev'], i['rule'], i['file'], i['line'] or 0)):
            v = i['v'] or {}
            w.writerow([safe(x) for x in (SEV[mode][i['sev']].capitalize(), ', '.join(QLABEL[q] for q in i['q']), i['rule'], R['names'][i['rule']]['name'], i['file'], i['line'] or '', i['message'], minutes(i['effort']),
                        ('yes' if i['key'] in new else 'no') if R['B'] else '', STATUS[v['status']][0] if v else 'Not reviewed', v.get('why', ''), v.get('fix', ''), i['key'])])


def find_chrome():
    win = [os.path.join(b, *p) for b in map(os.environ.get, ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA')) if b
           for p in (('Google', 'Chrome', 'Application', 'chrome.exe'), ('Microsoft', 'Edge', 'Application', 'msedge.exe'))]
    for c in [os.environ.get('CHROME'), *win, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Chromium.app/Contents/MacOS/Chromium',
              '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge', *map(shutil.which, ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge', 'chrome'))]:
        if c and os.path.exists(c): return c
    sys.exit('No Chrome, Chromium or Edge found for PDF output; set the CHROME environment variable to the browser executable')


def write_pdf(chrome, doc, hd, name, out):
    hf = os.path.join(hd, name + '.html'); pf = os.path.abspath(os.path.join(out, name + '.pdf'))
    with open(hf, 'w', encoding='utf-8') as f: f.write(doc)
    tmp = os.path.join(hd, name + '.pdf')  # printed aside first, so a failed print never leaves the old PDF looking current
    if os.path.exists(tmp): os.remove(tmp)
    subprocess.run([chrome, '--headless=new', '--disable-gpu', '--no-pdf-header-footer', f'--print-to-pdf={tmp}', pathlib.Path(hf).resolve().as_uri()], check=True, capture_output=True, timeout=300)
    if not os.path.exists(tmp): sys.exit(f'The browser did not write {name}.pdf')
    shutil.move(tmp, pf); print('  ' + pf)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', action='append', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--org', default=''); ap.add_argument('--date', default=datetime.date.today().isoformat())
    ap.add_argument('--summary', help='file name (without .pdf) of a summary across all configs'); ap.add_argument('--html-dir')
    a = ap.parse_args(); ctx = {'date': a.date, 'org': a.org}
    chrome = find_chrome(); os.makedirs(a.out, exist_ok=True)
    hd = a.html_dir or tempfile.mkdtemp(prefix='sonarqube-report-'); os.makedirs(hd, exist_ok=True)
    RS = [analyse(c) for c in a.config]; bad = 0
    for R in RS:
        i = R['P']['id']; b = f'{R["b"]["n"]} -> ' if R['b'] else ''
        print(f'{i}: {b}{R["a"]["n"]} issues, {len(R["fixed"])} fixed, {len(R["new"])} new; security {R["a"]["q"]["SECURITY"]}; verdicts {dict(R["status"])}')
        write_pdf(chrome, app_html(R, ctx), hd, i + '-sonarqube-report', a.out)
        write_csv(R, os.path.join(a.out, i + '-sonarqube-issues.csv'))
        if R['B']: write_fixed_csv(R, os.path.join(a.out, i + '-sonarqube-fixed.csv'))
        for p in R['problems']: print('  ' + p)
        bad += len(R['problems'])
    if a.summary: write_pdf(chrome, summary_html(RS, ctx), hd, a.summary, a.out)
    if bad: print(f'{bad} point(s) above to settle before the report is final.')


if __name__ == '__main__':
    main()
