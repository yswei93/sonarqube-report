#!/usr/bin/env python3
"""Create or refresh a report config from the snapshots, and print the review worklist.

Existing analysis is kept. A rule reviewed earlier that now has more issues than were reviewed is
listed again, so an old verdict does not silently cover new code.

Usage: init_config.py <id> <config.json> --after after.json [--before before.json]
"""
import argparse, collections, os
from common import SEV, is_todo, load_snapshot, read_json, verdict, where, write_json


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('id'); ap.add_argument('config'); ap.add_argument('--after', required=True); ap.add_argument('--before')
    a = ap.parse_args()
    S = load_snapshot(a.after)
    base = os.path.dirname(os.path.abspath(a.config))
    c = read_json(a.config) if os.path.exists(a.config) else {
        'id': a.id, 'title': S['name'], 'group': '', 'artifact': '', 'repo': '', 'before_label': 'Before', 'after_label': 'After',
        'before_src': '', 'after_src': S['analysis_version'], 'snapshots': {}, 'steps': [], 'rules': {}, 'issues': {},
        'testing': [], 'not_covered': [], 'follow_ups': []}
    c['snapshots']['after'] = os.path.relpath(a.after, base)
    if a.before: c['snapshots']['before'] = os.path.relpath(a.before, base)

    by = collections.defaultdict(list)
    for i in S['issues']:
        if i['must']: by[i['rule']].append(i)
    todo = 0
    for rk, L in sorted(by.items(), key=lambda kv: (min(i['sev'] for i in kv[1]), len(kv[1]))):
        r = c['rules'].setdefault(rk, {'status': 'in_triage', 'why': 'TODO: check these in the code', 'fix': ''})
        grown = not is_todo(r) and len(L) > r.get('reviewed', len(L))
        if is_todo(r): r['reviewed'] = len(L)
        open_ = [i for i in L if is_todo(verdict(c, i))]
        if not open_ and not grown: continue
        todo += 1
        sev = SEV[S['use_mode']][min(i['sev'] for i in L)]
        note = f' (reviewed {r["reviewed"]}, now {len(L)}: check the new ones, then update "reviewed")' if grown else ''
        print(f"\n{rk} [{sev}] x{len(L)} {S['rules'][rk]['name']}{note}")
        show = L if grown else open_
        for i in show[:15]: print(f"   {where(i)}  {i['message'][:110]}")
        if len(show) > 15: print(f'   ... {len(show) - 15} more')
    write_json(a.config, c)
    print(f'\n{a.config}: {todo} rule(s) to review')


if __name__ == '__main__':
    main()
