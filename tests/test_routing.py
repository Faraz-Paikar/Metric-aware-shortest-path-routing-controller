#!/usr/bin/env python3
"""Automated test: needs controller (Ryu) + Mininet running. Verifies discovery, flow-table traces,
all three metrics under Dijkstra, A* and Bellman-Ford (optimal cost checked against the test's own Bellman-Ford),
a live link change, load management (weighted round robin over the shortest paths) with a large-packet load test,
and measured delay: every link measured close to its configured delay, routing by measured delay, and a delay change
made with tc behind the controller's back that the controller must notice by measuring."""
import argparse, csv, json, os, sys, time, urllib.error, urllib.request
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
req(CTL + 'lb', {'enabled': False})  # start from plain shortest-path routing; load balancing is tested at the end
# The exact-cost checks compare with the topology file, so they run on configured delays; measured delay is tested at the end.
req(CTL + 'delays', {'source': 'configured'})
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
    metric = '%s/%s' % (st.get('algorithm', 'dijkstra'), metric)  # label checks and CSV rows with the algorithm too
    check('%s: cost optimal (%.2f)' % (metric, p['cost']), abs(p['cost'] - best) < 0.01, 'path ' + '>'.join(p['path']))
    ex = req(CTL + 'steps?src=%s&dst=%s' % (src, dst))
    check('%s: step-by-step log ends on the installed path' % metric, ex['steps'][-1]['kind'] == 'done' and
          [src] + ex['path'] + [dst] == p['path'] and abs(ex['cost'] - p['cost']) < 0.01, '%d steps' % len(ex['steps']))
    tr = req(CTL + 'trace?src=%s&dst=%s' % (src, dst))['path']
    check('%s: flow-table trace equals computed path' % metric, tr == p['path'], '>'.join(tr))
    check('%s: ping through installed rules' % metric, req(NET, {'op': 'ping', 'src': src, 'dst': dst})['ok'])
    check('%s: convergence <= %d ms' % (metric, args.deadline_ms), conv is not None and conv <= args.deadline_ms,
          '%s ms' % conv)
    rows.append([metric, '>'.join(p['path']), p['cost'], conv])
    return p


def set_algorithm(name):
    n0 = len(req(CTL + 'log')); req(CTL + 'algorithm', {'algorithm': name})
    wait_event('algorithm_change', n0)


dij = {}
for m in ('hop', 'capacity', 'delay'):
    n0 = len(req(CTL + 'log')); req(CTL + 'metric', {'metric': m})
    dij[m] = verify(m, wait_event('metric_change', n0))
check('changing the metric changes the path', len({tuple(p['path']) for p in dij.values()}) >= 2)

# the same three metrics with A* and with Bellman-Ford: each must find routes exactly as cheap as Dijkstra's
for algo in ('astar', 'bellman_ford'):
    set_algorithm(algo)
    check('algorithm switched to %s' % algo, req(CTL + 'state').get('algorithm') == algo)
    for m in ('hop', 'capacity', 'delay'):
        n0 = len(req(CTL + 'log')); req(CTL + 'metric', {'metric': m})
        p = verify(m, wait_event('metric_change', n0))
        check('%s/%s: same cost as Dijkstra (%.2f)' % (algo, m, dij[m]['cost']), abs(p['cost'] - dij[m]['cost']) < 0.01)

# live link change under the delay metric (still with Bellman-Ford): make a link on the current path slow
a, b = [n for n in p['path'] if n[0] == 's'][:2]
orig = next(l for l in req(CTL + 'state')['links'] if {l['a'], l['b']} == {a, b})
n0 = len(req(CTL + 'log'))
req(NET, {'op': 'link', 'a': a, 'b': b, 'bw': 100, 'delay': 100})
req(CTL + 'link', {'a': a, 'b': b, 'bw': 100, 'delay': 100})
new = verify('delay', wait_event('link_change', n0), {'k': {a, b}, 'delay': 100, 'bw': 100})['path']
check('link change moved traffic off %s-%s' % (a, b), not any({new[i], new[i + 1]} == {a, b} for i in range(len(new) - 1)))
req(NET, {'op': 'link', 'a': a, 'b': b, 'bw': orig['bw'], 'delay': orig['delay']})   # put the link back as it was
req(CTL + 'link', {'a': a, 'b': b, 'bw': orig['bw'], 'delay': orig['delay']})
set_algorithm('dijkstra')

# adding a link while the network runs: the controller must cost it by its real (reported) bandwidth and delay,
# never by a default, and route over it when it is the best choice
sws = sorted({s['id'] for s in topo['switches']}, key=lambda x: int(x[1:]))
linked = {frozenset((l['a'], l['b'])) for l in topo['links']}
pair = next(((x, y) for i, x in enumerate(sws) for y in sws[i + 1:] if frozenset((x, y)) not in linked), None)
if pair:
    x, y = pair
    n0 = len(req(CTL + 'log')); req(CTL + 'metric', {'metric': 'capacity'}); wait_event('metric_change', n0)
    check('add link %s-%s while running' % (x, y), req(NET, {'op': 'addlink', 'a': x, 'b': y, 'bw': 1000, 'delay': 0.5})['ok'])
    end, nl = time.time() + 20, None
    while time.time() < end and not nl:
        nl = next((l for l in req(CTL + 'state')['links'] if {l['a'], l['b']} == {x, y}), None)
        time.sleep(0.5)
    check('new link discovered', nl is not None)
    check('new link costed by its real values (1000 Mbps, 0.5 ms), not a default',
          bool(nl) and nl.get('known') and nl['bw'] == 1000 and nl['delay'] == 0.5, str(nl))
    time.sleep(1)
    st = req(CTL + 'state')
    p = next(q for q in st['paths'] if (q['src'], q['dst']) == (src, dst))
    d = {sw_of[src]: 0}
    for _ in sws:
        for l in st['links']:
            for u, v in ((l['a'], l['b']), (l['b'], l['a'])):
                if u in d and d[u] + 1000 / l['bw'] < d.get(v, 1e18):
                    d[v] = d[u] + 1000 / l['bw']
    check('capacity route optimal with the new link (%.2f)' % p['cost'], abs(p['cost'] - d[sw_of[dst]]) < 0.01,
          '>'.join(p['path']))
    req(NET, {'op': 'dellink', 'a': x, 'b': y})
    n0 = len(req(CTL + 'log')); req(CTL + 'metric', {'metric': 'hop'}); wait_event('metric_change', n0)

# load management: weighted round robin (WRR) of new flows over the shortest paths, tested by sending large packets
# (24 UDP flows of 1472-byte payloads, 1514 bytes on the wire) from src to dst under the hop metric
n0 = len(req(CTL + 'log')); req(CTL + 'lb', {'enabled': True}); wait_event('lb_on', n0)
check('load balancing switched on', req(CTL + 'lb')['enabled'])
lt = req(NET, {'op': 'lbtest', 'src': src, 'dst': dst})
check('load test: large packets arrived', lt.get('received', 0) > 0,
      '%s of %s packets, %s bytes each on the wire' % (lt.get('received'), lt.get('sent'), (lt.get('size') or {}).get('frame')))
v = req(CTL + 'lb?src=%s&dst=%s&stats=1' % (src, dst))
ws = [p['weight'] for p in v['paths']]
if len(ws) > 1:
    by = {f['sport']: f for f in v['flows'] if f['proto'] == 17}
    sent = lt.get('flows', [])
    cnt = [sum(1 for f in sent if f['sport'] in by and by[f['sport']]['path'] == i) for i in range(len(ws))]
    nb = [sum(by[f['sport']]['bytes'] or 0 for f in sent if f['sport'] in by and by[f['sport']]['path'] == i)
          for i in range(len(ws))]
    exp = [len(sent) * w / sum(ws) for w in ws]
    check('load test: every flow got a WRR path', bool(sent) and all(f['sport'] in by for f in sent),
          '%d of %d flows' % (sum(1 for f in sent if f['sport'] in by), len(sent)))
    check('load test: flows spread over all %d paths' % len(ws), all(c > 0 for c in cnt), 'flows per path %s' % cnt)
    check('load test: flows per path follow the weights %s (within 2)' % ':'.join(map(str, ws)),
          all(abs(c - e) <= 2 for c, e in zip(cnt, exp)), 'got %s, expected %s' % (cnt, ['%.1f' % e for e in exp]))
    check('load test: a heavier (shorter) path never carries fewer flows than a lighter one',
          all(cnt[i] >= cnt[j] for i in range(len(ws)) for j in range(len(ws)) if ws[i] > ws[j]))
    check("load test: each path's flow rules counted its bytes", all(b > 0 for c, b in zip(cnt, nb) if c), 'bytes per path %s' % nb)
else:
    print('[SKIP] load test spread: the network has only one route between %s and %s' % (src, dst))

# the other load management strategies, each with its own load test
def lb_run(mode, **extra):
    n0 = len(req(CTL + 'log')); req(CTL + 'lb', dict(extra, mode=mode)); wait_event('lb_config', n0)
    req(CTL + 'lb', {'reset': True})   # a fresh start for every load test, as the dashboard does
    lt = req(NET, {'op': 'lbtest', 'src': src, 'dst': dst})
    v = req(CTL + 'lb?src=%s&dst=%s' % (src, dst))
    by = {f['sport']: f['path'] for f in v['flows'] if f['proto'] == 17}
    sent = lt.get('flows', [])
    cnt = [sum(1 for f in sent if by.get(f['sport']) == i) for i in range(len(v['paths']))]
    seq = [tuple(v['paths'][by[f['sport']]]['path']) if f['sport'] in by else None for f in sent]  # path of each flow
    v['seq'] = seq
    return v, lt, cnt, sum(1 for f in sent if f['sport'] in by)


v, lt, cnt, placed = lb_run('random')
if (v.get('pool') or 0) > 1:
    check('random: every flow got a path and flows landed on more than one path (of %d loop-free paths)' % v['pool'],
          placed == len(lt.get('flows', [])) and sum(1 for c in cnt if c) >= 2, 'flows per path %s' % cnt)
    check('random: every path drawn is a loop-free path from %s to %s' % (src, dst),
          all(p['path'][0] == src and p['path'][-1] == dst and len(set(p['path'])) == len(p['path']) for p in v['paths']))
    first = v['seq']
    v, lt, cnt, placed = lb_run('random')
    check('random: a second load test draws a new random set of paths', v['seq'] != first,
          '%d different paths this time' % sum(1 for c in cnt if c))
info = req(CTL + 'lb')
opts = info['metric2_options']   # the two metrics other than the routing metric
check('second metric choices are the two metrics other than the routing metric (%s): %s' % (info.get('metric') or
      req(CTL + 'state')['metric'], ', '.join(opts)), sorted(opts + [req(CTL + 'state')['metric']]) == sorted(['hop', 'capacity', 'delay']))
try:
    req(CTL + 'lb', {'metric2': req(CTL + 'state')['metric']}); refused = False
except urllib.error.HTTPError as e:
    refused = e.code == 400
check('the routing metric is refused as the second metric', refused)
v, lt, cnt, placed = lb_run('metric2', metric2='capacity' if 'capacity' in opts else opts[0])
if len(cnt) > 1:
    ws = [p['weight'] for p in v['paths']]
    exp = [placed * w / sum(ws) for w in ws]
    c2 = [p['cost2'] for p in v['paths']]
    check('second metric aware (%s): a path cheaper by %s never gets a lower weight (costs %s, weights %s)'
          % (v['metric2_used'], v['metric2_used'], c2, ws),
          v['metric2_used'] != v['metric'] and
          all(ws[i] >= ws[j] for i in range(len(ws)) for j in range(len(ws)) if c2[i] < c2[j]))
    check('second metric aware: flows per path follow the weights (within 2)', all(abs(c - e) <= 2 for c, e in zip(cnt, exp)),
          'got %s, expected %s' % (cnt, ['%.1f' % e for e in exp]))
v, lt, cnt, placed = lb_run('second')
if len(cnt) > 1:
    check('second shortest path: every flow took path 2 (%s)' % '>'.join(v['paths'][1]['path']),
          placed == len(lt.get('flows', [])) and cnt[1] == placed and placed > 0, 'flows per path %s' % cnt)
    check('second shortest path: large packets arrived', lt.get('received', 0) > 0)
req(CTL + 'lb', {'mode': 'wrr'})

n0 = len(req(CTL + 'log')); req(CTL + 'lb', {'enabled': False}); wait_event('lb_off', n0)
check('load balancing switched off, routes back on the shortest path', not req(CTL + 'lb')['enabled'] and
      req(CTL + 'trace?src=%s&dst=%s' % (src, dst))['path'] ==
      next(x for x in req(CTL + 'state')['paths'] if (x['src'], x['dst']) == (src, dst))['path'])

# ---------- measured delay: the controller times probe packets across every link (GET /api/delays) ----------
def link_of(d, x, y):
    return next((l for l in d['links'] if {l['a'], l['b']} == {x, y}), None)


def wait_delays(ok, timeout=45):
    end = time.time() + timeout
    while True:
        d = req(CTL + 'delays')
        if ok(d) or time.time() > end:
            return d
        time.sleep(1)


def best_by(st, key, a, b):
    """Cheapest switch path cost a -> b, with every link costed by st['links'][i][key] (Bellman-Ford)."""
    d = {a: 0}
    for _ in st['switches']:
        for l in st['links']:
            for u, v in ((l['a'], l['b']), (l['b'], l['a'])):
                if u in d and d[u] + l[key] < d.get(v, 1e18):
                    d[v] = d[u] + l[key]
    return d.get(b)


drows = []
d = wait_delays(lambda d: d['links'] and all(l['measured'] is not None and l['samples'] >= 6 for l in d['links']))
check('every link has a measured delay', bool(d['links']) and all(l['measured'] is not None for l in d['links']),
      '%d links, %d probe rounds' % (len(d['links']), d['probes']['rounds']))
for l in d['links']:
    tol = max(1.0, 0.2 * l['configured'])
    ok = l['measured'] is not None and abs(l['measured'] - l['configured']) <= tol
    check('measured delay %s-%s close to configured' % (l['a'], l['b']), ok, '%s ms measured, %g ms configured (allowed +-%.1f)'
          % ('-' if l['measured'] is None else '%.2f' % l['measured'], l['configured'], tol))
    drows.append(['%s-%s' % (l['a'], l['b']), l['configured'], l['measured'], l['median'], l['max'], l['samples'],
                  None if l['measured'] is None else round(l['measured'] - l['configured'], 3)])

n0 = len(req(CTL + 'log'))
req(CTL + 'delays', {'source': 'measured'})
req(CTL + 'metric', {'metric': 'delay'}); wait_event('metric_change', n0)
st = req(CTL + 'state')
p = next(x for x in st['paths'] if (x['src'], x['dst']) == (src, dst))
best = best_by(st, 'delay_used', sw_of[src], sw_of[dst])
check('delay route is the cheapest by MEASURED delays (%.2f ms)' % p['cost'], best is not None and abs(p['cost'] - best) < 0.01,
      '>'.join(p['path']))

# Slow one link of that route with tc only: nobody tells the controller, it can only find out by measuring.
a, b = [n for n in p['path'] if n[0] == 's'][:2]
conf = link_of(d, a, b)['configured']
slow = conf + 50
t0, n0 = time.time(), len(req(CTL + 'log'))
req(NET, {'op': 'tcdelay', 'a': a, 'b': b, 'delay': slow})
d2 = wait_delays(lambda d: (link_of(d, a, b) or {}).get('used', 0) >= slow - 10, 45)
detect = time.time() - t0
l2 = link_of(d2, a, b)
check('controller noticed a %g ms -> %g ms change on %s-%s made with tc only' % (conf, slow, a, b),
      l2['used'] >= slow - 10, 'measured %.2f ms after %.1f s (configured still %g ms)' % (l2['used'], detect, l2['configured']))
check('configured delay was not touched (the change was found by measuring)', l2['configured'] == conf)
time.sleep(1)
st = req(CTL + 'state')
p2 = next(x for x in st['paths'] if (x['src'], x['dst']) == (src, dst))
best = best_by(st, 'delay_used', sw_of[src], sw_of[dst])
check('route recomputed from the measured delay: cheapest by measured delays (%.2f ms)' % p2['cost'],
      best is not None and abs(p2['cost'] - best) < 0.01, '>'.join(p2['path']))
rr = [e for e in req(CTL + 'log')[n0:] if e['event'] == 'delay_reroute' and e['conv_ms'] != '']
check('reroute logged with its convergence time', bool(rr), '%s ms' % (rr[-1]['conv_ms'] if rr else '-'))
tr = req(CTL + 'trace?src=%s&dst=%s' % (src, dst))['path']
check('flow-table trace follows the new route', tr == p2['path'], '>'.join(tr))
drows.append(['%s-%s hidden change to %g ms' % (a, b, slow), conf, l2['used'], None, None, None,
              'detected after %.1f s' % detect])

req(NET, {'op': 'tcdelay', 'a': a, 'b': b, 'delay': conf})   # undo the tc change
d3 = wait_delays(lambda d: (link_of(d, a, b) or {}).get('used', 1e9) <= conf + max(1.0, 0.2 * conf), 30)
check('delay back to normal is noticed too', link_of(d3, a, b)['used'] <= conf + max(1.0, 0.2 * conf),
      '%.2f ms' % link_of(d3, a, b)['used'])
n0 = len(req(CTL + 'log')); req(CTL + 'metric', {'metric': 'hop'}); wait_event('metric_change', n0)

with open(os.path.join(ROOT, 'logs', 'test_results.csv'), 'w', newline='') as f:
    w = csv.writer(f); w.writerow(['metric', 'path', 'cost', 'convergence_ms']); w.writerows(rows)
with open(os.path.join(ROOT, 'logs', 'delay_results.csv'), 'w', newline='') as f:
    w = csv.writer(f); w.writerow(['link', 'configured_ms', 'measured_ms', 'median_ms', 'max_ms', 'samples', 'difference_ms'])
    w.writerows(drows)
print('\n%d/%d checks passed. Timestamped events: logs/events.csv, delay samples: logs/delays.csv, '
      'delay summary: logs/delay_results.csv' % (sum(results), len(results)))
sys.exit(0 if all(results) else 1)
