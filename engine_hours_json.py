#!/usr/bin/env python3
"""Write ~/boat-dashboard-app/static/engine-hours.json for the Boat dashboard app Engines tab (the owner approved, Dec 15, 2026).
Read-only on ~/engine/status.json and ~/engine-runs/runs.csv. Keys are the physical engines.
runs.csv columns use Signal K naming, so they are swapped: physical port = stbd_hours_end, physical stbd = port_hours_end."""
import csv, json, os, sys
from datetime import datetime, timezone, timedelta
HOME = os.path.expanduser('~')
STATUS = HOME + '/engine/status.json'
RUNS = HOME + '/engine-runs/runs.csv'
OUT = HOME + '/boat-dashboard-app/static/engine-hours.json'
OIL = HOME + '/boat-dashboard-app/static/engine-oil.json'
ET = timezone(timedelta(hours=-5))

def fnum(x):
    try:
        if x is None or str(x).strip() == '':
            return None
        return float(x)
    except Exception:
        return None

def main():
    out = {'generated_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'port': {}, 'stbd': {}}
    try:
        st = json.load(open(STATUS))
    except Exception:
        st = {}
    out['running'] = st.get('running')
    out['status_updated_utc'] = st.get('updated')
    last = {'port': None, 'stbd': None}
    try:
        rows = list(csv.DictReader(open(RUNS)))
        for r in reversed(rows):  # newest row first; fall back to older rows if a value is blank
            for side, col in (('port', 'stbd_hours_end'), ('stbd', 'port_hours_end')):
                if last[side] is None and fnum(r.get(col)) is not None:
                    t = r.get('end_utc') or r.get('start_utc')
                    lab = ''
                    try:
                        d = datetime.fromisoformat(t.replace('Z', '+00:00')).astimezone(ET)
                        lab = d.strftime('%b ') + str(d.day)
                    except Exception:
                        pass
                    last[side] = {'hours': fnum(r.get(col)), 'run_end_utc': t, 'label': lab}
    except Exception as e:
        out['runs_error'] = str(e)
    for side in ('port', 'stbd'):
        s = st.get(side) or {}
        live = fnum(s.get('hours'))
        lk = last[side]
        e = {'rpm': fnum(s.get('rpm')), 'coolant_f': fnum(s.get('coolant_f'))}
        if live is not None:
            e.update(hours=live, hours_src='live')
        elif lk:
            e.update(hours=lk['hours'], hours_src='last_run', last_run_label=lk['label'], last_run_end_utc=lk['run_end_utc'])
        else:
            e.update(hours=None, hours_src=None)
        out[side] = e
    # Oil change countdown config. interval 250 h is a placeholder.
    try:
        oil = json.load(open(OIL))
    except Exception:
        oil = {}
    out['oil'] = {'interval_h': fnum(oil.get('interval_h')) if isinstance(oil, dict) else None,
                  'port': {'last_change_h': fnum((oil.get('port') or {}).get('last_change_h'))} if isinstance(oil, dict) else {'last_change_h': None},
                  'stbd': {'last_change_h': fnum((oil.get('stbd') or {}).get('last_change_h'))} if isinstance(oil, dict) else {'last_change_h': None}}
    tmp = OUT + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(out, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, OUT)

if __name__ == '__main__':
    main()
