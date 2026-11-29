#!/usr/bin/env python3
"""Automated test: needs controller (Ryu) + Mininet running. Verifies discovery, flow-table traces,
all three metrics (optimal cost checked against an independent Bellman-Ford), and a live link change."""
import argparse, csv, json, os, sys, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CTL, NET = 'http://127.0.0.1:8081/api/', 'http://127.0.0.1:8090/cmd'
ap = argparse.ArgumentParser(); ap.add_argument('--deadline-ms', type=float, default=2000)
args = ap.parse_args()


def req(url, body=None):
    r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                               headers={'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(r, timeout=20))


results = []
def check(name, ok, detail=''):
    results.append(ok); print('[%s] %s %s' % ('PASS' if ok else 'FAIL', name, detail))


def optimum(topo, metric, a, b, slow=None):
    def cost(l):
        if slow and {l['a'], l['b']} == slow['k']:
            l = dict(l, delay=slow['delay'], bw=slow['bw'])
        return 1 if metric == 'hop' else 1000 / l['bw'] if metric == 'capacity' else l['delay']
    edges = [(l['a'], l['b'], cost(l)) for l in topo['links'] if l['a'][0] == l['b'][0] == 's']
    d = {a: 0}
    for _ in range(len(topo['switches'])):
        for u, v, c in edges:
            for x, y in ((u, v), (v, u)):
                if x in d and d[x] + c < d.get(y, 1e18):
                    d[y] = d[x] + c
    return d[b]


def wait_event(kind, n0, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        ev = [e for e in req(CTL + 'log')[n0:] if e['event'] == kind and e['conv_ms'] != '']
        if ev:
            return float(ev[-1]['conv_ms'])
        time.sleep(0.2)
    return None


topo = json.load(open(os.path.join(ROOT, 'state', 'last_topology.json')))
hosts = [h['id'] for h in topo['hosts']]
sw_of = {}
for l in topo['links']:
    if l['a'][0] == 'h': sw_of[l['a']] = l['b']
    if l['b'][0] == 'h': sw_of[l['b']] = l['a']
for i, a in enumerate(hosts):
    for b in hosts[i + 1:]:
        req(NET, {'op': 'ping', 'src': a, 'dst': b, 'count': 3})
src, dst = hosts[0], hosts[-1]
st = req(CTL + 'state')
check('switches discovered match topology', set(st['switches']) == {s['id'] for s in topo['switches']})
check('links discovered match topology', {frozenset((l['a'], l['b'])) for l in st['links']} ==
      {frozenset((l['a'], l['b'])) for l in topo['links'] if l['a'][0] == l['b'][0] == 's'})
check('hosts discovered match topology', {h['id'] for h in st['hosts']} == set(hosts))
check('end-to-end ping %s->%s' % (src, dst), req(NET, {'op': 'ping', 'src': src, 'dst': dst})['ok'])

rows = []
def verify(metric, conv, slow=None):
    st = req(CTL + 'state')
    p = next(x for x in st['paths'] if (x['src'], x['dst']) == (src, dst))
    best = optimum(topo, metric, sw_of[src], sw_of[dst], slow)
    check('%s: cost optimal (%.2f)' % (metric, p['cost']), abs(p['cost'] - best) < 0.01, 'path ' + '>'.join(p['path']))
    tr = req(CTL + 'trace?src=%s&dst=%s' % (src, dst))['path']
    check('%s: flow-table trace equals computed path' % metric, tr == p['path'], '>'.join(tr))
    check('%s: ping through installed rules' % metric, req(NET, {'op': 'ping', 'src': src, 'dst': dst})['ok'])
    check('%s: convergence <= %d ms' % (metric, args.deadline_ms), conv is not None and conv <= args.deadline_ms,
          '%s ms' % conv)
    rows.append([metric, '>'.join(p['path']), p['cost'], conv])
    return p['path']


paths = []
for m in ('hop', 'capacity', 'delay'):
    n0 = len(req(CTL + 'log')); req(CTL + 'metric', {'metric': m})
    paths.append(verify(m, wait_event('metric_change', n0)))
check('changing the metric changes the path', len({tuple(p) for p in paths}) >= 2)

# live link change under the delay metric: make a link on the current path slow
a, b = [n for n in paths[-1] if n[0] == 's'][:2]
n0 = len(req(CTL + 'log'))
req(NET, {'op': 'link', 'a': a, 'b': b, 'bw': 100, 'delay': 100})
req(CTL + 'link', {'a': a, 'b': b, 'bw': 100, 'delay': 100})
new = verify('delay', wait_event('link_change', n0), {'k': {a, b}, 'delay': 100, 'bw': 100})
check('link change moved traffic off %s-%s' % (a, b), not any({new[i], new[i + 1]} == {a, b} for i in range(len(new) - 1)))
req(NET, {'op': 'link', 'a': a, 'b': b, 'bw': 100, 'delay': 1})
req(CTL + 'link', {'a': a, 'b': b, 'bw': 100, 'delay': 1})

with open(os.path.join(ROOT, 'logs', 'test_results.csv'), 'w', newline='') as f:
    w = csv.writer(f); w.writerow(['metric', 'path', 'cost', 'convergence_ms']); w.writerows(rows)
print('\n%d/%d checks passed. Timestamped events: logs/events.csv' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
