#!/usr/bin/env python3
"""Mininet's standard topologies (the ones `mn --topo ...` knows) as topology files for this project.

Each topology is built by Mininet's own classes: MinimalTopo, SingleSwitchTopo, SingleSwitchReversedTopo and
LinearTopo from mininet.topo, TreeTopo and TorusTopo from mininet.topolib. The result is converted to the
dashboard's JSON format:

- Nodes are renamed to s1, s2, ... and h1, h2, ... in the order Mininet created them, because the controller
  maps names to datapath IDs, IPs and MACs. Topologies whose Mininet names already look like that (all except
  torus, and linear with more than one host per switch) keep them. The Mininet name is kept as 'mn_name'.
- Every link keeps the port numbers Mininet gave it ('port_a', 'port_b'), so run_topo.py wires the network
  exactly as `mn` would. This is what makes 'reversed' differ from 'single': h1 is on the highest port.
- Switch-to-switch links get the bandwidth and delay asked for (Mininet's topologies set none, and this project
  never routes on made-up values).
- Each node gets a position for the dashboard's map.

Command line, to write a topology file without the dashboard (uses `mn --topo` syntax):
    python3 mininet_topos.py tree,depth=2,fanout=3 --bw 100 --delay 1 -o topologies/tree.json
"""
import argparse, json, re, sys

# name: (label, module, class, description, [(param, label, default, min, max)], layout)
KINDS = {
    'minimal': ('Minimal', 'mininet.topo', 'MinimalTopo',
                'One switch, two hosts (mn --topo minimal).', [], 'star'),
    'single': ('Single switch', 'mininet.topo', 'SingleSwitchTopo',
               'k hosts on one switch (mn --topo single,k).', [('k', 'hosts', 3, 1, 254)], 'star'),
    'reversed': ('Single switch, reversed ports', 'mininet.topo', 'SingleSwitchReversedTopo',
                 'Like single, but h1 is on the highest switch port (mn --topo reversed,k).',
                 [('k', 'hosts', 3, 1, 254)], 'star'),
    'linear': ('Linear', 'mininet.topo', 'LinearTopo',
               'k switches in a chain, n hosts on each (mn --topo linear,k,n).',
               [('k', 'switches', 4, 1, 64), ('n', 'hosts per switch', 1, 1, 8)], 'linear'),
    'tree': ('Tree', 'mininet.topolib', 'TreeTopo',
             'A tree of switches, fanout children per switch, hosts at the leaves (mn --topo tree,depth,fanout).',
             [('depth', 'depth', 2, 1, 6), ('fanout', 'fanout', 2, 1, 8)], 'tree'),
    'torus': ('Torus', 'mininet.topolib', 'TorusTopo',
              'An x by y grid of switches whose edges wrap around, n hosts on each (mn --topo torus,x,y,n). '
              'It has loops; the controller routes around them.',
              [('x', 'x', 3, 3, 10), ('y', 'y', 3, 3, 10), ('n', 'hosts per switch', 1, 1, 4)], 'torus'),
}
MAX_HOSTS = 254   # host N gets 10.0.0.N/24
MAX_SWITCHES = 254


def kinds():
    """What the dashboard shows: every topology with its parameters and their defaults."""
    return [{'kind': k, 'label': v[0], 'desc': v[3], 'source': '%s.%s' % (v[1], v[2]),
             'params': [{'name': p, 'label': l, 'default': d, 'min': lo, 'max': hi} for p, l, d, lo, hi in v[4]]}
            for k, v in KINDS.items()]


def check_params(kind, params):
    """Whole numbers within each parameter's range, missing ones filled in with the default."""
    if kind not in KINDS:
        raise ValueError('Unknown Mininet topology "%s". Pick one of: %s' % (kind, ', '.join(KINDS)))
    out = {}
    for p, label, dflt, lo, hi in KINDS[kind][4]:
        v = params.get(p, dflt)
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise ValueError('%s must be a whole number.' % label.capitalize())
        if not lo <= v <= hi:
            raise ValueError('%s must be between %d and %d.' % (label.capitalize(), lo, hi))
        out[p] = v
    unknown = set(params) - set(out)
    if unknown:
        raise ValueError('%s takes no parameter %s.' % (KINDS[kind][0], ', '.join(sorted(unknown))))
    # Check the size before building, so a huge tree is refused instead of built
    sw, hs = size(kind, out)
    if hs > MAX_HOSTS or sw > MAX_SWITCHES:
        raise ValueError('That makes %d switches and %d hosts; at most %d of each fit (host N gets 10.0.0.N).'
                         % (sw, hs, MAX_HOSTS))
    return out


def size(kind, p):
    """(switches, hosts) a topology will have."""
    if kind == 'minimal':
        return 1, 2
    if kind in ('single', 'reversed'):
        return 1, p['k']
    if kind == 'linear':
        return p['k'], p['k'] * p['n']
    if kind == 'tree':
        f, d = p['fanout'], p['depth']
        return (d if f == 1 else (f ** d - 1) // (f - 1)), f ** d
    return p['x'] * p['y'], p['x'] * p['y'] * p['n']


def build_mininet(kind, params):
    """The Mininet Topo object, built by Mininet's own class."""
    import importlib
    _label, module, cls, _desc, _params, _layout = KINDS[kind]
    return getattr(importlib.import_module(module), cls)(**params)


def name_of(kind, p):
    """A file-safe name, e.g. tree_2_3, like mn's --topo tree,2,3."""
    return '_'.join([kind] + [str(p[x[0]]) for x in KINDS[kind][4]])


def mn_arg(kind, p):
    return ','.join([kind] + ['%s=%d' % (x[0], p[x[0]]) for x in KINDS[kind][4]])


def to_topology(topo, kind, params, bw, delay):
    """Mininet Topo -> this project's topology dict."""
    # Rename in creation order: s1.. for switches, h1.. for hosts
    sw_names, host_names = list(topo.switches(sort=False)), list(topo.hosts(sort=False))
    rename = {n: 's%d' % i for i, n in enumerate(sw_names, 1)}
    rename.update({n: 'h%d' % i for i, n in enumerate(host_names, 1)})
    links = []
    for src, dst, info in topo.links(sort=True, withInfo=True):   # the order Mininet itself adds them in
        n1, n2 = info.get('node1', src), info.get('node2', dst)
        l = {'a': rename[n1], 'b': rename[n2]}
        if info.get('port1') is not None:
            l['port_a'] = int(info['port1'])
        if info.get('port2') is not None:
            l['port_b'] = int(info['port2'])
        if topo.isSwitch(n1) and topo.isSwitch(n2):
            l['bw'], l['delay'] = float(bw), float(delay)
        links.append(l)
    switches = [{'id': rename[n]} for n in sw_names]
    hosts = [{'id': rename[n]} for n in host_names]
    for n, node in zip(sw_names + host_names, switches + hosts):
        if rename[n] != n:
            node['mn_name'] = n
    layout(KINDS[kind][5], switches, hosts, links, params)
    return {'name': name_of(kind, params), 'switches': switches, 'hosts': hosts, 'links': links,
            'mininet': {'topo': kind, 'params': params, 'class': '%s.%s' % (KINDS[kind][1], KINDS[kind][2]),
                        'mn': 'mn --topo ' + mn_arg(kind, params), 'bw': float(bw), 'delay': float(delay)}}


def build(kind, params=None, bw=100, delay=1):
    """Build a Mininet standard topology and return it as a topology dict. Raises ValueError for bad input,
    ImportError if Mininet is not installed."""
    params = check_params(kind, dict(params or {}))
    try:
        bw, delay = float(bw), float(delay)
    except (TypeError, ValueError):
        raise ValueError('Bandwidth and delay must be numbers.')
    if bw <= 0 or delay < 0:
        raise ValueError('Switch links need a bandwidth above 0 and a delay of 0 or more.')
    return to_topology(build_mininet(kind, params), kind, params, bw, delay)


# ---------- positions on the dashboard's map (x and y between 0 and 1) ----------

def spread(n, lo=0.06, hi=0.94):
    return [0.5] if n == 1 else [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def neighbours(links):
    adj = {}
    for l in links:
        adj.setdefault(l['a'], []).append(l['b'])
        adj.setdefault(l['b'], []).append(l['a'])
    return adj


def layout(how, switches, hosts, links, p):
    pos = {}
    adj = neighbours(links)
    num = lambda n: int(n[1:])
    if how == 'linear':
        xs = spread(len(switches))
        for s, x in zip(switches, xs):
            pos[s['id']] = (x, 0.3)
            hs = sorted((h for h in adj.get(s['id'], []) if h[0] == 'h'), key=num)
            w = min(0.8 / max(len(switches), 1), 0.12)
            for h, dx in zip(hs, spread(len(hs), -w / 2, w / 2) if len(hs) > 1 else [0]):
                pos[h] = (x + dx, 0.75)
    elif how == 'torus':
        x, y = p['x'], p['y']
        for idx, s in enumerate(switches):   # created row by row: s1 is (1,1), s2 is (1,2), ...
            i, j = divmod(idx, y)
            # A slight slant keeps the wrap-around links from lying on top of the grid lines
            px = 0.08 + 0.72 * (j / (y - 1)) + 0.14 * (i / (x - 1))
            py = 0.06 + 0.72 * (i / (x - 1)) + 0.14 * (j / (y - 1))
            pos[s['id']] = (px, py)
            hs = sorted((h for h in adj.get(s['id'], []) if h[0] == 'h'), key=num)
            for k, h in enumerate(hs):
                pos[h] = (px + 0.05 + 0.03 * k, py + 0.05)
    else:   # star and tree: a tree drawn top-down from s1, hosts at the bottom
        root = switches[0]['id']
        depth, children, order = {root: 0}, {}, [root]
        for n in order:   # breadth-first
            for m in sorted(adj.get(n, []), key=lambda q: (q[0] == 'h', num(q))):
                if m not in depth:
                    depth[m] = depth[n] + 1
                    children.setdefault(n, []).append(m)
                    order.append(m)
        leaves = []

        def walk(n):
            if not children.get(n):
                leaves.append(n)
            for c in children.get(n, []):
                walk(c)
        walk(root)
        for leaf, x in zip(leaves, spread(len(leaves))):
            pos[leaf] = x
        for n in reversed(order):
            if children.get(n):
                pos[n] = sum(pos[c] for c in children[n]) / len(children[n])
        top = max(depth.values()) or 1
        ys = {n: 0.08 + 0.84 * depth[n] / top for n in depth}
        pos = {n: (pos[n], ys[n]) for n in pos}
    for node in switches + hosts:
        x, y = pos.get(node['id'], (0.5, 0.5))
        node['x'], node['y'] = round(min(1.0, max(0.0, x)), 4), round(min(1.0, max(0.0, y)), 4)


# ---------- command line ----------

def parse_mn_arg(s):
    """'tree,2,3' or 'tree,depth=2,fanout=3' (the syntax of mn --topo) -> (kind, params)."""
    parts = [x.strip() for x in s.split(',') if x.strip()]
    if not parts:
        raise ValueError('Give a topology, e.g. tree,2,3')
    kind, params = parts[0].lower(), {}
    if kind not in KINDS:
        raise ValueError('Unknown Mininet topology "%s". Pick one of: %s' % (kind, ', '.join(KINDS)))
    names = [x[0] for x in KINDS[kind][4]]
    for i, a in enumerate(parts[1:]):
        m = re.fullmatch(r'(\w+)=(.*)', a)
        if m:
            params[m.group(1)] = m.group(2)
        elif i < len(names):
            params[names[i]] = a
        else:
            raise ValueError('%s takes at most %d parameters.' % (kind, len(names)))
    return kind, params


def main(argv=None):
    ap = argparse.ArgumentParser(description='Write one of Mininet\'s standard topologies as a topology file.',
                                 epilog='Topologies: ' + '; '.join('%s (%s)' % (k, ', '.join(p[0] for p in v[4]) or
                                                                                  'no parameters')
                                                                   for k, v in KINDS.items()))
    ap.add_argument('topo', help='as for mn --topo, e.g. minimal, single,4, linear,4,2, tree,depth=2,fanout=3, torus,3,3')
    ap.add_argument('--bw', type=float, default=100, help='bandwidth of every switch-to-switch link, Mbps (default 100)')
    ap.add_argument('--delay', type=float, default=1, help='delay of every switch-to-switch link, ms (default 1)')
    ap.add_argument('-o', '--out', help='file to write (default: print it)')
    a = ap.parse_args(argv)
    try:
        t = build(*parse_mn_arg(a.topo), bw=a.bw, delay=a.delay)
    except ValueError as e:
        ap.error(str(e))
    text = json.dumps(t, indent=1)
    if a.out:
        with open(a.out, 'w') as f:
            f.write(text + '\n')
        print('Wrote %s: %d switches, %d hosts, %d links (%s)' % (a.out, len(t['switches']), len(t['hosts']),
                                                                  len(t['links']), t['mininet']['mn']), file=sys.stderr)
    else:
        print(text)


if __name__ == '__main__':
    main()
