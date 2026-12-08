"""Metric-aware shortest-path routing controller (Ryu, OpenFlow 1.3).
Discovery -> Dijkstra, A* or Bellman-Ford under hop / capacity / delay cost -> per-pair flow rules.
Optional load management of new flows over the K shortest paths (OFPT_FLOW_MOD per flow), by one of four strategies:
weighted round robin, random, second-metric aware, or second shortest path.
Link delay is measured by the controller itself (timestamped probe packets + OpenFlow echo), see "measured delay".
REST API on the Ryu WSGI port (8081) is used by the dashboard and the test script."""
import csv, heapq, json, os, random, statistics, struct, time
from collections import deque
from functools import reduce
from math import gcd
from datetime import datetime
from ryu.app.wsgi import ControllerBase, WSGIApplication, route
from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
from ryu.lib import hub
from ryu.lib.packet import arp, ethernet, ipv4, packet, tcp, udp
from ryu.ofproto import ofproto_v1_3
from ryu.topology import event as tev
from webob import Response

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOPO_FILE = os.environ.get('TOPO_FILE', os.path.join(ROOT, 'state', 'last_topology.json'))
LOG_FILE = os.path.join(ROOT, 'logs', 'events.csv')
REF_BW = 1000.0  # capacity cost = REF_BW / bw (Mbps)
METRICS = ('hop', 'capacity', 'delay')
ALGOS = ('dijkstra', 'astar', 'bellman_ford')  # shortest-path search used to pick each route
COOKIE, ALL = 0x5D, 0xffffffffffffffff  # every forwarding rule this controller installs carries this cookie
OWN = 0xff  # cookie mask: the low byte 0x5D marks every rule of ours (shortest-path, catch and load-balancing rules)
# Load management (weighted round robin over the K shortest paths). Its rules carry their own cookies:
#   CATCH_COOKIE  on a pair's ingress switch, sends each new IPv4 flow of the pair to the controller (priority 15);
#   LB_COOKIE     per-flow rules along the path WRR picked (priority 20), with a per-flow sequence number in bits 16+.
CATCH_COOKIE, LB_COOKIE, KIND = 0x25D, 0x15D, 0xffff  # KIND masks the rule type out of a cookie
PRIO_BASE, PRIO_CATCH, PRIO_LB = 10, 15, 20
LB_IDLE = 20        # a balanced flow's rules expire after this many idle seconds; its next packet is balanced afresh
WRR_SCALE = 12      # weights are round(WRR_SCALE * cheapest cost / path cost), reduced by their gcd
RANDOM_POOL_MAX = 1000   # random mode draws from at most this many loop-free paths per pair (found in random order)
# Load management strategies: how each new flow of a pair is given one of the pair's candidate paths
LB_MODES = {'wrr': 'weighted round robin', 'random': 'random', 'metric2': 'second-metric aware',
            'second': 'second shortest path'}
# A link whose bandwidth/delay nobody has reported yet (e.g. one added while the network runs) must not look like a
# fast link: until run_topo.py reports its real values it is treated as very slow, so routes avoid it.
UNKNOWN = {'bw': 1.0, 'delay': 1000.0, 'known': False}
# Measured delay. Every PROBE_INTERVAL seconds the controller
#   1. sends every switch u a "loop" probe (OFPT_PACKET_OUT to OFPP_TABLE): it misses every rule and comes straight
#      back as a PACKET_IN. Its time, loop(u), is controller -> u -> controller INCLUDING the switch's slow path for
#      unmatched packets, which an OpenFlow echo does not include (echo RTT is reported too, for comparison);
#   2. sends a link probe (EtherType PROBE_TYPE, carrying sending switch, receiving switch and send time) out of every
#      switch-to-switch port. It crosses the link, misses every rule on the far switch and comes back as a PACKET_IN.
#      Its trip is controller -> u, link u -> v, v -> controller, so
#         link delay = probe time - (loop(u) + loop(v)) / 2.
#   Probes are sent one at a time, PROBE_GAP apart, so none waits behind another in the controller.
# Each link keeps its last DELAY_WINDOW probe times (both directions) and each switch its last DELAY_WINDOW loop
# times. The measured delay uses the LOWEST of each (the "base delay", like BBR's min-RTT filter): scheduling noise in
# the switches, the controller or the VM can only add time, never remove it, so
#     measured delay = min(probe times) - (min loop(u) + min loop(v)) / 2
# is the link's own delay, while the median and maximum of the samples show the jitter. A rise is adopted once every sample in the window shows it (DELAY_WINDOW / 2 rounds, ~15-20 s); a fall at once.
# Routes use a new measured value only when it moves by more than DELAY_HYST_MS and DELAY_HYST_REL of the value in
# use, so small changes never make routes flap. Every sample is written to logs/delays.csv.
DELAY_LOG = os.path.join(ROOT, 'logs', 'delays.csv')
PROBE_TYPE = 0x88B5                       # IEEE "local experimental" EtherType: no switch rule of ours matches it
PROBE_SRC, PROBE_DST = '02:5d:00:00:00:01', '02:5d:00:00:00:02'
PROBE_INTERVAL = 2.0                      # seconds between probe rounds
PROBE_GAP = 0.04                          # seconds between two probes of one round
DELAY_WINDOW = 10                         # samples kept per link (both directions: 5 probe rounds = 10 s) and per switch
DELAY_MIN_SAMPLES = 3                     # a link is "measured" once it has this many samples
DELAY_HYST_MS, DELAY_HYST_REL = 1.0, 0.15
DELAY_SOURCES = ('measured', 'configured')


class MetricRouter(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {'wsgi': WSGIApplication}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.dps, self.adj, self.sw_ports = {}, {}, {}  # adj[u][v] = port on u toward v
        self.hosts, self.ip2mac = {}, {}                # mac -> {id, ip, dpid, port}
        self.paths = {}                                 # (src_mac, dst_mac) -> {path, cost}
        self.metric, self.algo, self.attrs = 'hop', 'dijkstra', self.load_attrs()
        self.flow_cache, self.waits, self.event_log = {}, [], deque(maxlen=300)
        # Load management: off by default. k = most paths per pair, stretch = longest third-or-later path, as a multiple of
        # the shortest path's cost (so balancing stays on the shortest paths and never takes a long detour).
        # mode = strategy (LB_MODES); metric2 = the second metric for 'metric2': one of the metrics other than the
        # routing metric (None until one is chosen).
        self.lb = {'enabled': False, 'mode': 'wrr', 'metric2': None, 'k': 3, 'stretch': 3.0}
        self.rng = random.Random()
        self.lb_paths = {}     # (src switch, dst switch) -> [{path, cost, weight, cur, picks}], computed when needed
        self.lb_pool = {}      # random mode: (src switch, dst switch) -> every loop-free path between them
        self.lb_flows = {}     # (src_mac, dst_mac, ip_proto, sport, dport) -> the flow's WRR assignment
        self.lb_seq = 0
        # Measured delay (see PROBE_TYPE above). delay_source: which delay the 'delay' metric uses.
        self.delay_source = 'measured'
        self.echo = {}        # dpid -> deque of echo round trips (ms), reported for comparison
        self.loops = {}       # dpid -> deque of loop-probe round trips (ms): the baseline subtracted
        self.dsamples = {}    # (u, v) sorted -> deque of {'t', 'ms', 'raw', 'dir'}
        self.dapplied = {}    # (u, v) sorted -> measured delay (ms) the routes use now
        self.dreset = {}      # (u, v) sorted -> time the link's settings last changed: older probes are ignored
        self.probes = {'sent': 0, 'received': 0, 'rounds': 0}
        # Live view (dashboard "Live delay" tab): every probe receipt, numbered, and every round's sent/received count.
        self.dfeed, self.dseq = deque(maxlen=4000), 0
        self.rounds = deque(maxlen=200)
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, 'w', newline='') as f:
            csv.writer(f).writerow(['ts', 'event', 'metric', 'conv_ms', 'total_cost', 'detail'])
        with open(DELAY_LOG, 'w', newline='') as f:
            csv.writer(f).writerow(['ts', 'link', 'direction', 'sample_ms', 'raw_ms', 'loop_src_ms', 'loop_dst_ms',
                                    'measured_ms', 'configured_ms'])
        kw['wsgi'].register(Api, {'app': self})
        hub.spawn(self.probe_loop)

    # ---------- cost model + Dijkstra / A* / Bellman-Ford (the "core mechanism") ----------
    def load_attrs(self):
        at = {}
        try:
            for l in json.load(open(TOPO_FILE))['links']:
                if l['a'][0] == 's' and l['b'][0] == 's':
                    d = l.get('delay')
                    at[tuple(sorted((int(l['a'][1:]), int(l['b'][1:]))))] = {
                        'bw': float(l.get('bw') or 100), 'delay': float(1 if d is None else d)}
        except Exception as e:
            self.logger.warning('no topology attributes: %s', e)
        return at

    def attr(self, u, v):
        return self.attrs.get(tuple(sorted((u, v))), UNKNOWN)

    def delay(self, u, v):
        """The delay (ms) the 'delay' metric uses for link u-v: the measured one when delay_source is 'measured' and
        the link has been measured since its settings last changed, otherwise the configured (topology) value."""
        k = tuple(sorted((u, v)))
        if self.delay_source == 'measured' and k in self.dapplied:
            return self.dapplied[k]
        return self.attr(u, v)['delay']

    def cost(self, u, v, metric=None):
        a, m = self.attr(u, v), metric or self.metric
        if m == 'hop':
            return 1.0
        return REF_BW / a['bw'] if m == 'capacity' else max(self.delay(u, v), 0.001)

    def path_cost(self, path, metric=None):
        return sum(self.cost(path[j], path[j + 1], metric) for j in range(len(path) - 1))

    def metric2_options(self):
        """The metrics the second metric can be: hop, capacity or delay, except the routing metric selected now."""
        return [m for m in METRICS if m != self.metric]

    def metric2(self):
        """The second metric used by the 'metric2' strategy: the chosen one, if it differs from the routing metric.
        If none was chosen, or the routing metric has since been switched to it, the first of the other two metrics
        (in the order hop, capacity, delay) is used; the choice comes back when the routing metric changes again."""
        m = self.lb.get('metric2')
        return m if m in self.metric2_options() else self.metric2_options()[0]

    def neighbors(self, u):
        """Switches next to u over links seen working in both directions (rules are installed both ways)."""
        return [v for v in sorted(self.adj.get(u, {})) if u in self.adj.get(v, {})]

    @staticmethod
    def walk_back(prev, src, dst):
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        return path[::-1]

    def search(self, src, dst, h=None, steps=None):
        """Best-first search shared by both algorithms. Switches leave the queue in order of f = g + h, where g is the
        cost from src so far and h the estimate of the cost still to go. Dijkstra is this search with h = 0 everywhere;
        A* passes the heuristic below. Returns (path, cost, switches settled) or None.
        If `steps` is a list, every step is appended to it so the dashboard can show the search as it happened."""
        h = h or {}
        hv = lambda n: h.get(n, 0.0)
        log = steps.append if steps is not None else None
        g, prev, pq, seen = {src: 0.0}, {}, [(hv(src), 0.0, src)], set()
        if log:
            log({'kind': 'start', 'node': src, 'g': 0.0, 'h': hv(src), 'f': hv(src)})
        while pq:
            f, d, u = heapq.heappop(pq)
            if u in seen:
                if log:  # an older, dearer queue entry for a switch that is already settled
                    log({'kind': 'skip', 'node': u, 'g': d, 'best': g[u]})
                continue
            seen.add(u)
            if log:
                log({'kind': 'settle', 'node': u, 'g': d, 'h': hv(u), 'f': f, 'path': self.walk_back(prev, src, u),
                     'queue': self.queue_view(pq, seen)})
            if u == dst:
                break
            for v in self.neighbors(u):
                if v in seen:
                    continue  # settled switches already have their cheapest cost
                c = self.cost(u, v)
                nd, old = d + c, g.get(v)
                better = old is None or nd < old - 1e-9
                if better:
                    g[v], prev[v] = nd, u
                    heapq.heappush(pq, (nd + hv(v), nd, v))
                if log:
                    log({'kind': 'relax', 'node': v, 'from': u, 'cost': c, 'g': nd, 'old': old, 'h': hv(v),
                         'f': nd + hv(v), 'better': better})
        if dst not in seen:
            if log:
                log({'kind': 'fail', 'node': dst})
            return None
        path = self.walk_back(prev, src, dst)
        if log:
            log({'kind': 'done', 'node': dst, 'path': path, 'g': g[dst], 'settled': len(seen)})
        return path, g[dst], len(seen)

    @staticmethod
    def queue_view(pq, seen):
        """Switches still waiting in the queue, cheapest first, as [switch, g, f] (only each one's best entry)."""
        best = {}
        for f, d, n in pq:
            if n not in seen and (n not in best or f < best[n][1]):
                best[n] = (d, f)
        return sorted(([n, d, f] for n, (d, f) in best.items()), key=lambda x: (x[2], x[1], x[0]))

    def dijkstra(self, src, dst, steps=None):
        return self.search(src, dst, None, steps)

    def heuristic(self, dst):
        """A* lower bound on the cost from every switch to dst, as {switch: (hops, h)}.
        Switches have no coordinates, so the bound is built from the graph itself:
        h(u) = (fewest hops from u to dst, by BFS) x (cheapest link cost under the current metric).
        Any real route from u needs at least that many links, each costing at least the cheapest link, so h never
        overestimates (admissible); and h(u) <= cost(u, v) + h(v) for every link (consistent), so A* returns the same
        optimal route as Dijkstra while expanding fewer switches when the bound is tight (exact under the hop metric)."""
        hops, q = {dst: 0}, deque([dst])
        while q:
            u = q.popleft()
            for v in self.neighbors(u):
                if v not in hops:
                    hops[v] = hops[u] + 1
                    q.append(v)
        return {n: (k, k * self.min_cost()) for n, k in hops.items()}

    def min_link(self):
        """The cheapest working link under the current metric, as (cost, u, v), or None: the link the A* estimate uses.
        Its cost is 1 under hop, 1000 / bw of the highest-bandwidth link under capacity, the lowest delay under delay."""
        return min(((self.cost(u, v), u, v) for u in self.adj for v in self.neighbors(u) if u < v), default=None)

    def min_cost(self):
        m = self.min_link()
        return m[0] if m else 0.0

    def astar(self, src, dst, steps=None):
        h = {n: x[1] for n, x in self.heuristic(dst).items()}
        if src not in h:  # BFS from dst never reached src: no route
            if steps is not None:
                steps += [{'kind': 'start', 'node': src, 'g': 0.0, 'h': 0.0, 'f': 0.0}, {'kind': 'fail', 'node': dst}]
            return None
        return self.search(src, dst, h, steps)

    def bellman_ford(self, src, dst, steps=None):
        """Bellman-Ford: no queue. Each round checks every link in both directions and lowers a switch's cost whenever
        going through the link is cheaper. After round k every route of at most k links is known, so at most
        (switches - 1) rounds are needed; it stops early after a round that changes nothing. Unlike Dijkstra it would
        still be correct with negative link costs, and a change in round (switches) would reveal a negative cycle.
        Returns (path, cost, link checks) or None. With `steps`, logs each round and every link that lowered a cost."""
        log = steps.append if steps is not None else None
        nodes = sorted(self.adj)
        edges = [(u, v) for u in nodes for v in self.neighbors(u)]
        g, prev, checks = {src: 0.0}, {}, 0
        if log:
            log({'kind': 'start', 'node': src, 'g': 0.0, 'links': len(edges)})
        for k in range(1, len(nodes) + 1):
            changed = 0
            if log:
                log({'kind': 'round', 'round': k})
            for u, v in edges:
                if u not in g:
                    continue  # u not reached yet: nothing to offer v
                checks += 1
                c = self.cost(u, v)
                nd, old = g[u] + c, g.get(v)
                if old is None or nd < old - 1e-9:
                    g[v], prev[v] = nd, u
                    changed += 1
                    if log:
                        log({'kind': 'relax', 'node': v, 'from': u, 'cost': c, 'g': nd, 'old': old, 'better': True})
            if log:
                log({'kind': 'round_end', 'round': k, 'changed': changed,
                     'dist': [[n, g[n]] for n in nodes if n in g]})
            if not changed:
                break
            if k == len(nodes):  # still improving after |V| rounds: a negative cycle (impossible with these metrics)
                if log:
                    log({'kind': 'negcycle'})
                return None
        if dst not in g:
            if log:
                log({'kind': 'fail', 'node': dst})
            return None
        path = self.walk_back(prev, src, dst)
        if log:
            log({'kind': 'done', 'node': dst, 'path': path, 'g': g[dst], 'checks': checks, 'rounds': k})
        return path, g[dst], checks

    def route(self, src, dst, steps=None):
        """Cheapest switch path src -> dst with the selected algorithm: (path, cost, work) or None. Work is the number
        of switches settled (Dijkstra, A*) or of link checks (Bellman-Ford)."""
        fn = {'astar': self.astar, 'bellman_ford': self.bellman_ford}.get(self.algo, self.dijkstra)
        return fn(src, dst, steps)

    def explain(self, src, dst):
        """Run the selected algorithm once more for one pair of switches and return every step, for the dashboard."""
        steps, nm = [], lambda n: 's%d' % n
        res = self.route(src, dst, steps)
        for s in steps:
            if s['kind'] == 'relax':  # the link's bandwidth and delay, so the dashboard can say why it costs what it does
                at = self.attr(s['from'], s['node'])
                s['bw'], s['delay'] = at['bw'], self.delay(s['from'], s['node'])
            for k in ('node', 'from'):
                if k in s:
                    s[k] = nm(s[k])
            if 'path' in s:
                s['path'] = [nm(n) for n in s['path']]
            if 'queue' in s:
                s['queue'] = [[nm(n), d, f] for n, d, f in s['queue']]
            if 'dist' in s:
                s['dist'] = [[nm(n), d] for n, d in s['dist']]
        heur, ml, m = None, None, self.min_link()
        if self.algo == 'astar':
            heur = {nm(n): {'hops': k, 'h': v} for n, (k, v) in sorted(self.heuristic(dst).items())}
        if m:
            at = self.attr(m[1], m[2])
            ml = {'a': nm(m[1]), 'b': nm(m[2]), 'cost': m[0], 'bw': at['bw'], 'delay': self.delay(m[1], m[2])}
        return {'algorithm': self.algo, 'metric': self.metric, 'src': nm(src), 'dst': nm(dst),
                'min_cost': m[0] if m else 0.0, 'min_link': ml, 'heuristic': heur, 'steps': steps,
                'path': [nm(n) for n in res[0]] if res else None, 'cost': res[1] if res else None,
                'settled': res[2] if res else None}

    # ---------- rule installation ----------
    def add_flow(self, sw, sm, dm, port, prio=PRIO_BASE, cookie=COOKIE, fields=None, idle=0, flags=0):
        """OFPT_FLOW_MOD (add): packets sm -> dm (plus any extra match `fields`) leave switch `sw` by `port`."""
        dp = self.dps.get(sw)
        if not dp:
            return
        p = dp.ofproto_parser
        dp.send_msg(p.OFPFlowMod(datapath=dp, cookie=cookie, priority=prio, idle_timeout=idle, flags=flags,
                                 match=p.OFPMatch(eth_src=sm, eth_dst=dm, **(fields or {})),
                                 instructions=[p.OFPInstructionActions(dp.ofproto.OFPIT_APPLY_ACTIONS,
                                                                       [p.OFPActionOutput(port, 0xffff)])]))

    def del_flow(self, sw, sm, dm):
        dp = self.dps.get(sw)
        if dp:
            p, o = dp.ofproto_parser, dp.ofproto
            dp.send_msg(p.OFPFlowMod(datapath=dp, command=o.OFPFC_DELETE, out_port=o.OFPP_ANY,
                                     out_group=o.OFPG_ANY, match=p.OFPMatch(eth_src=sm, eth_dst=dm)))

    def del_flows(self, sw, port=None):
        """Remove this controller's forwarding rules on a switch: all of them, or only those sending out of `port`.
        Used when a link dies (so no rule keeps pushing packets into it) and when a switch (re)connects
        (so rules left by an earlier controller run cannot carry traffic the controller knows nothing about)."""
        dp = self.dps.get(sw)
        if dp:
            p, o = dp.ofproto_parser, dp.ofproto
            dp.send_msg(p.OFPFlowMod(datapath=dp, command=o.OFPFC_DELETE, table_id=o.OFPTT_ALL, cookie=COOKIE,
                                     cookie_mask=OWN, out_port=o.OFPP_ANY if port is None else port,
                                     out_group=o.OFPG_ANY, match=p.OFPMatch()))

    def install_pair(self, sm, dm, touched):
        s, d = self.hosts[sm], self.hosts[dm]
        res, old = self.route(s['dpid'], d['dpid']), self.paths.get((sm, dm))
        if not old or not res or res[0] != old['path']:
            for sw in list(self.dps):  # every switch off the new route, not just the old route: no stray rules survive
                if not res or sw not in res[0]:
                    self.del_flow(sw, sm, dm); self.del_flow(sw, dm, sm); touched.add(sw)
        if not res:
            self.paths.pop((sm, dm), None); self.paths.pop((dm, sm), None)
            return None
        path, c, n = res
        self.paths[(sm, dm)] = {'path': path, 'cost': c, 'expanded': n}
        self.paths[(dm, sm)] = {'path': path[::-1], 'cost': c, 'expanded': n}
        for i, sw in enumerate(path):
            self.add_flow(sw, sm, dm, self.adj[sw][path[i + 1]] if i + 1 < len(path) else d['port'])
            self.add_flow(sw, dm, sm, self.adj[sw][path[i - 1]] if i > 0 else s['port'])
            touched.add(sw)
        if self.lb['enabled']:
            self.add_catch(sm, dm)
            self.add_catch(dm, sm)
        return res

    def recompute(self, reason):
        t0, touched = time.time(), set()
        self.lb_paths, self.lb_pool = {}, {}  # costs or links changed: the paths are found again
        if self.lb['enabled']:
            self.lb_flush(catch=False)       # balanced flows are re-balanced over the new paths by their next packet
            touched |= set(self.dps)
        for sm, dm in sorted(k for k in self.paths if k[0] < k[1]):
            self.install_pair(sm, dm, touched)
        self.barrier(touched, reason, t0)

    # ---------- load management: weighted round robin over the K shortest paths ----------
    def k_shortest(self, src, dst, k, metric=None):
        """Yen's algorithm: up to k loop-free switch paths src -> dst, cheapest first, as [(path, cost)].
        Under the routing metric the first one is the route the selected algorithm installs (so path 1 is always the
        shortest path in use); with another `metric` every path and cost is worked out under that metric instead;
        each further one is the cheapest path that leaves an earlier one at some switch (the spur) by a link no
        earlier path with the same beginning took, without revisiting the switches before the spur."""
        def sp(start, banned_nodes, banned_links):
            g, prev, pq, seen = {start: 0.0}, {}, [(0.0, start)], set()
            while pq:
                d, u = heapq.heappop(pq)
                if u in seen:
                    continue
                seen.add(u)
                if u == dst:
                    return self.walk_back(prev, start, dst), d
                for v in self.neighbors(u):
                    if v in seen or v in banned_nodes or (u, v) in banned_links:
                        continue
                    nd = d + self.cost(u, v, metric)
                    if v not in g or nd < g[v] - 1e-9:
                        g[v], prev[v] = nd, u
                        heapq.heappush(pq, (nd, v))
            return None
        first = self.route(src, dst) if metric in (None, self.metric) else sp(src, set(), set())
        if not first:
            return []
        found, cand = [(first[0], first[1])], []
        while len(found) < k:
            last = found[-1][0]
            for i in range(len(last) - 1):
                root = last[:i + 1]
                banned = {(p[i], p[i + 1]) for p, _ in found if p[:i + 1] == root}
                r = sp(last[i], set(root[:-1]), banned)
                if r:
                    path = root[:-1] + r[0]
                    cost = self.path_cost(path, metric)
                    if all(path != p for p, _ in found + cand):
                        cand.append((path, cost))
            if not cand:
                break
            cand.sort(key=lambda x: (x[1], len(x[0]), x[0]))
            found.append(cand.pop(0))
        return found

    @staticmethod
    def inverse_weights(costs):
        """Integer weights proportional to 1 / cost: round(12 x cheapest / cost), reduced by their gcd."""
        best = min(costs) if costs else 0.0
        ws = [WRR_SCALE if c <= 0 or best <= 0 else max(1, int(round(WRR_SCALE * best / c))) for c in costs]
        g = reduce(gcd, ws) if ws else 1
        return [w // g for w in ws]

    def lb_routes(self, src, dst):
        """A pair's candidate paths and their weights under the selected strategy (cached until the next recompute).
        Candidates are the K shortest paths under the routing metric (K at least 2). The shortest and the second
        shortest are always kept, whatever their costs, so every pair the network gives two routes has a second
        path to balance onto; only the third path onwards must cost at most `stretch` x the shortest.
          wrr      weight proportional to 1 / cost (routing metric): the shortest path carries the most flows.
          random   not limited to the K shortest: every new flow takes a path drawn uniformly at random from ALL
                   loop-free paths between the two switches (random_pool). The list starts with the shortest path
                   (the installed route) and grows as flows draw new paths; every path in the pool is equally likely.
          metric2  the candidates plus the shortest path under the second metric (the metric-aware path; if that is
                   the routing metric's shortest path too, the second metric's next best path), each weighted by
                   1 / cost under the second metric (for example capacity while routing by hop count), so the
                   metric-aware path gets the most flows and the shortest path stays the primary route.
          second   all balanced flows take the second shortest path,
                   moving them off the shortest path, which keeps the pair's other traffic; weight 1 there, 0 elsewhere."""
        key = (src, dst)
        if key not in self.lb_paths:
            mode = self.lb['mode']
            ps = self.k_shortest(src, dst, max(2, int(self.lb['k'])))
            if mode == 'random':   # only the shortest path to start with; lb_pick adds every path a flow draws
                self.lb_paths[key] = [self.route_entry(p, c) for p, c in ps[:1]]
                return self.lb_paths[key]
            best = ps[0][1] if ps else 0.0
            # a pair whose next path is a long detour (h4 -> h5 under delay in seven_switch: 5 ms direct, 20 ms
            # round) still gets it as the second path; its weight (1 / cost) keeps its share small
            ps = ps[:2] + [(p, c) for p, c in ps[2:] if c <= best * self.lb['stretch'] + 1e-9]
            m2, aware = self.metric2(), None
            if mode == 'metric2' and ps:
                aware = next((p for p, _ in self.k_shortest(src, dst, 2, m2) if p != ps[0][0]), None)
                if aware and all(aware != p for p, _ in ps):
                    ps.append((aware, self.path_cost(aware)))
            c2 = [self.path_cost(p, m2) for p, _ in ps]
            if mode == 'random':
                ws = [1] * len(ps)
            elif mode == 'metric2':
                ws = self.inverse_weights(c2)
            elif mode == 'second':
                ws = [1 if i == 1 else 0 for i in range(len(ps))]
            else:
                ws = self.inverse_weights([c for _, c in ps])
            self.lb_paths[key] = [{'path': p, 'cost': c, 'cost2': x, 'weight': w, 'cur': 0, 'picks': 0,
                                   'aware': p == aware} for (p, c), x, w in zip(ps, c2, ws)]
        return self.lb_paths[key]

    def route_entry(self, path, cost):
        return {'path': path, 'cost': cost, 'cost2': self.path_cost(path, self.metric2()), 'weight': 1, 'cur': 0,
                'picks': 0, 'aware': False}

    def random_pool(self, src, dst):
        """Every loop-free switch path src -> dst over working links (at most RANDOM_POOL_MAX, found by a depth-first
        search that tries neighbours in random order, so a capped pool is still a random sample)."""
        key = (src, dst)
        if key not in self.lb_pool:
            pool, stack = [], [(src, [src])]
            while stack and len(pool) < RANDOM_POOL_MAX:
                u, path = stack.pop()
                if u == dst:
                    pool.append(path)
                    continue
                nxt = [v for v in self.neighbors(u) if v not in path]
                self.rng.shuffle(nxt)
                stack += [(v, path + [v]) for v in nxt]
            self.lb_pool[key] = pool
        return self.lb_pool[key]

    def lb_balanceable(self, src, dst):
        """True if a pair has more than one path to share its flows over under the selected strategy."""
        if self.lb['mode'] == 'random':
            return len(self.random_pool(src, dst)) > 1
        return len(self.lb_routes(src, dst)) > 1

    def lb_pick(self, routes, src, dst):
        """The path for a new flow. Random: a path drawn uniformly from all loop-free paths of the pair, a new random
        draw for every flow (added to the pair's list the first time it is drawn). Otherwise smooth WRR over the
        weights (with 'second' that always lands on the second shortest path, the only one with a weight)."""
        if self.lb['mode'] == 'random':
            p = self.rng.choice(self.random_pool(src, dst))
            r = next((x for x in routes if x['path'] == p), None)
            if r is None:
                r = self.route_entry(p, self.path_cost(p))
                routes.append(r)
            r['picks'] += 1
            return r
        return self.wrr_pick(routes)

    @staticmethod
    def wrr_pick(routes):
        """Smooth weighted round robin (as in nginx): every path's counter grows by its weight, the largest counter
        wins and drops by the total weight. Weights 3:2:2 give the order 1 2 3 1 2 3 1 ..., so over every
        (sum of weights) flows each path gets exactly its weight's share, spread out rather than in bursts."""
        total = sum(r['weight'] for r in routes)
        for r in routes:
            r['cur'] += r['weight']
        best = max(routes, key=lambda r: r['cur'])   # ties go to the earlier, cheaper path
        best['cur'] -= total
        best['picks'] += 1
        return best

    @staticmethod
    def l4_fields(proto, sport, dport):
        f = {'eth_type': 0x0800, 'ip_proto': proto}
        if proto == 6:
            f.update(tcp_src=sport, tcp_dst=dport)
        elif proto == 17:
            f.update(udp_src=sport, udp_dst=dport)
        return f

    def add_catch(self, sm, dm):
        """On sm's ingress switch, send every IPv4 packet sm -> dm that no per-flow rule matches to the controller,
        so each new flow gets a path from WRR. Only for pairs with more than one path to share: for a pair left with a
        single path (say after a link went down) the rule is removed, so its packets stay off the controller."""
        s, d = self.hosts[sm], self.hosts[dm]
        dp = self.dps.get(s['dpid'])
        if not dp:
            return
        p, o = dp.ofproto_parser, dp.ofproto
        if self.lb_balanceable(s['dpid'], d['dpid']):
            self.add_flow(s['dpid'], sm, dm, o.OFPP_CONTROLLER, PRIO_CATCH, CATCH_COOKIE, {'eth_type': 0x0800})
        else:
            dp.send_msg(p.OFPFlowMod(datapath=dp, command=o.OFPFC_DELETE_STRICT, priority=PRIO_CATCH, out_port=o.OFPP_ANY,
                                     out_group=o.OFPG_ANY, match=p.OFPMatch(eth_src=sm, eth_dst=dm, eth_type=0x0800)))

    def lb_assign(self, sm, dm, pkt):
        """Give a new flow (source and destination host, IP protocol, TCP/UDP ports) the next path in the WRR order
        and install it: one OFPT_FLOW_MOD per switch per direction, matching exactly this flow, at a priority above
        the pair's shortest-path rules. Returns the assignment, or None if the pair has nothing to balance."""
        ip = pkt.get_protocol(ipv4.ipv4)
        l4 = pkt.get_protocol(tcp.tcp) or pkt.get_protocol(udp.udp)
        sport, dport = (l4.src_port, l4.dst_port) if l4 else (0, 0)
        fk = (sm, dm, ip.proto, sport, dport)
        if fk in self.lb_flows:  # more packets of the flow reached us before its rules were in place
            return self.lb_flows[fk]
        s, d = self.hosts[sm], self.hosts[dm]
        routes = self.lb_routes(s['dpid'], d['dpid'])
        if not routes or not self.lb_balanceable(s['dpid'], d['dpid']):
            return None
        r = self.lb_pick(routes, s['dpid'], d['dpid'])
        if any(sw not in self.dps for sw in r['path']):
            return None
        path, self.lb_seq = r['path'], self.lb_seq + 1
        cookie = LB_COOKIE | (self.lb_seq << 16)
        fwd, rev = self.l4_fields(ip.proto, sport, dport), self.l4_fields(ip.proto, dport, sport)
        flags = self.dps[path[0]].ofproto.OFPFF_SEND_FLOW_REM
        for i in reversed(range(len(path))):  # last switch first, so the flow's packets never outrun its rules
            sw = path[i]
            self.add_flow(sw, sm, dm, self.adj[sw][path[i + 1]] if i + 1 < len(path) else d['port'],
                          PRIO_LB, cookie, fwd, LB_IDLE, flags if i == 0 else 0)
            self.add_flow(sw, dm, sm, self.adj[sw][path[i - 1]] if i > 0 else s['port'], PRIO_LB, cookie, rev, LB_IDLE)
        idx = routes.index(r)
        e = {'pair': (sm, dm), 'proto': ip.proto, 'sport': sport, 'dport': dport, 'path': path, 'idx': idx,
             'cookie': cookie, 't': time.time()}
        self.lb_flows[fk] = e
        name = {1: 'ICMP', 6: 'TCP', 17: 'UDP'}.get(ip.proto, 'IP proto %d' % ip.proto)
        self.log('lb_flow', '%s-%s %s%s: %s, path %d of %d (weight %d of %d) %s' % (
            s['id'], d['id'], name, ' %d->%d' % (sport, dport) if l4 else '', self.mode_label(), idx + 1, len(routes),
            r['weight'], sum(x['weight'] for x in routes), '>'.join('s%d' % n for n in path)), '', round(r['cost'], 3))
        return e

    def lb_flush(self, catch=True):
        """Delete the per-flow WRR rules (and with `catch`, the rules that send new flows to the controller)."""
        for dp in self.dps.values():
            p, o = dp.ofproto_parser, dp.ofproto
            for c in (LB_COOKIE, CATCH_COOKIE) if catch else (LB_COOKIE,):
                dp.send_msg(p.OFPFlowMod(datapath=dp, command=o.OFPFC_DELETE, table_id=o.OFPTT_ALL, cookie=c,
                                         cookie_mask=KIND, out_port=o.OFPP_ANY, out_group=o.OFPG_ANY,
                                         match=p.OFPMatch()))
        self.lb_flows = {}

    def mode_label(self):
        m = self.lb['mode']
        return LB_MODES[m] + (' (%s)' % self.metric2() if m == 'metric2' else '')

    def lb_reset(self):
        """Start load balancing afresh (the dashboard does this before every load test): forget every pair's paths,
        WRR counters and random draws, and delete the per-flow rules, so the test's flows are placed from a clean
        state (exact WRR shares; in random mode, a new random draw of paths every time)."""
        t0 = time.time()
        self.lb_paths, self.lb_pool = {}, {}
        if self.lb['enabled']:
            self.lb_flush(catch=False)
        self.barrier(set(self.dps), 'lb_reset', t0)

    def set_lb(self, enabled=None, k=None, stretch=None, mode=None, metric2=None):
        if mode is not None and mode not in LB_MODES:   # check everything before changing anything
            raise ValueError('mode must be one of %s' % ', '.join(LB_MODES))
        if metric2 is not None and metric2 not in self.metric2_options():
            raise ValueError('metric2 must be a metric other than the routing metric (%s): %s'
                             % (self.metric, ' or '.join(self.metric2_options())))
        k = None if k is None else int(k)
        stretch = None if stretch is None else float(stretch)
        if mode is not None:
            self.lb['mode'] = mode
        if metric2 is not None:
            self.lb['metric2'] = metric2
        if k is not None:
            self.lb['k'] = max(2, min(int(k), 8))
        if stretch is not None:
            self.lb['stretch'] = max(1.0, float(stretch))
        was = self.lb['enabled']
        if enabled is not None:
            self.lb['enabled'] = bool(enabled)
        if was and not self.lb['enabled']:
            t0 = time.time()
            self.lb_flush(catch=True)      # traffic falls back to each pair's shortest-path rules
            self.lb_paths, self.lb_pool = {}, {}
            self.barrier(set(self.dps), 'lb_off', t0)
        else:
            self.recompute('lb_on' if self.lb['enabled'] and not was else 'lb_config')
        if mode is not None or metric2 is not None:
            self.log('lb_mode', self.mode_label())

    def lb_view(self, src, dst, stats=False):
        """The WRR paths for one host pair (ids such as h1), their weights, and the flows currently balanced over
        them. With `stats`, each flow's packet and byte counters are read from its rule on the ingress switch."""
        by = {h['id']: (m, h) for m, h in self.hosts.items()}
        if src not in by or dst not in by:
            return {'error': 'host not discovered yet: %s' % (src if src not in by else dst)}
        (sm, sh), (dm, dh) = by[src], by[dst]
        routes = self.lb_routes(sh['dpid'], dh['dpid'])
        flows = [e for e in self.lb_flows.values() if e['pair'] == (sm, dm)]
        if stats:
            self.refresh_flows()
        out = []
        for e in sorted(flows, key=lambda e: e['t']):
            row = next((r for r in self.flow_cache.get('s%d' % e['path'][0], []) if r.get('cookie') == e['cookie']
                        and r['src'] == sm), None) if stats else None
            out.append({'proto': e['proto'], 'sport': e['sport'], 'dport': e['dport'], 'path': e['idx'],
                        'pkts': row['pkts'] if row else None, 'bytes': row['bytes'] if row else None})
        total = sum(r['weight'] for r in routes) or 1
        rnd = self.lb['mode'] == 'random'
        pool = len(self.random_pool(sh['dpid'], dh['dpid'])) if rnd else None
        nm = lambda n: 's%d' % n
        paths = []
        for i, r in enumerate(routes):
            mine = [f for f in out if f['path'] == i]
            paths.append({'path': [src] + [nm(n) for n in r['path']] + [dst], 'cost': round(r['cost'], 3),
                          'cost2': round(r['cost2'], 3), 'aware': r.get('aware', False),
                          # random: every path of the pool is equally likely, so each one's chance is 1 / pool
                          'weight': r['weight'], 'share': 1.0 / pool if rnd else r['weight'] / total,
                          'flows': len(mine), 'picks': r['picks'],
                          'pkts': sum(f['pkts'] or 0 for f in mine) if stats else None,
                          'bytes': sum(f['bytes'] or 0 for f in mine) if stats else None})
        return dict(self.lb_info(), src=src, dst=dst, metric=self.metric, paths=paths, flows=out, pool=pool)

    def lb_info(self):
        return dict(self.lb, flows=len(self.lb_flows), metric2_used=self.metric2(),
                    metric2_options=self.metric2_options(), mode_label=self.mode_label(),
                    modes=LB_MODES)

    def barrier(self, touched, reason, t0):
        xids = set()
        for sw in touched:
            dp = self.dps.get(sw)
            if dp:
                r = dp.ofproto_parser.OFPBarrierRequest(dp); dp.send_msg(r); xids.add(r.xid)
        self.waits.append({'xids': xids, 't0': t0, 'reason': reason})
        self.finish_waits()

    def finish_waits(self):
        for w in [w for w in self.waits if not w['xids']]:
            self.waits.remove(w)
            ps = [(k, v) for k, v in self.paths.items() if k[0] < k[1]]
            detail = '; '.join('%s-%s: %s' % (self.hosts[k[0]]['id'], self.hosts[k[1]]['id'],
                               '>'.join('s%d' % n for n in v['path'])) for k, v in ps)
            self.log(w['reason'], detail, round((time.time() - w['t0']) * 1000, 1),
                     round(sum(v['cost'] for _, v in ps), 3))

    def log(self, event, detail='', conv='', cost=''):
        row = [datetime.utcnow().isoformat(timespec='milliseconds'), event, self.metric, conv, cost, detail]
        self.event_log.append(dict(zip(['ts', 'event', 'metric', 'conv_ms', 'total_cost', 'detail'], row)))
        with open(LOG_FILE, 'a', newline='') as f:
            csv.writer(f).writerow(row)

    # ---------- OpenFlow + topology events ----------
    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def features(self, ev):
        dp = ev.msg.datapath
        p = dp.ofproto_parser
        self.dps[dp.id] = dp
        self.del_flows(dp.id)  # start clean: forget rules from an earlier controller run
        dp.send_msg(p.OFPFlowMod(datapath=dp, priority=0, match=p.OFPMatch(), instructions=[
            p.OFPInstructionActions(dp.ofproto.OFPIT_APPLY_ACTIONS,
                                    [p.OFPActionOutput(dp.ofproto.OFPP_CONTROLLER, dp.ofproto.OFPCML_NO_BUFFER)])]))

    @set_ev_cls(tev.EventSwitchEnter)
    def sw_enter(self, ev):
        self.sw_ports[ev.switch.dp.id] = {p.port_no for p in ev.switch.ports if p.port_no < 0xffffff00}
        self.adj.setdefault(ev.switch.dp.id, {})
        self.log('switch_discovered', 's%d' % ev.switch.dp.id)

    @set_ev_cls(tev.EventSwitchLeave)
    def sw_leave(self, ev):
        n = ev.switch.dp.id
        self.dps.pop(n, None); self.adj.pop(n, None); self.sw_ports.pop(n, None)
        for v in self.adj.values():
            v.pop(n, None)
        self.log('switch_lost', 's%d' % n)
        self.recompute('switch_down')

    @set_ev_cls(tev.EventLinkAdd)
    def link_add(self, ev):
        l = ev.link
        self.adj.setdefault(l.src.dpid, {})[l.dst.dpid] = l.src.port_no
        if l.src.dpid in self.adj.get(l.dst.dpid, {}):
            k = tuple(sorted((l.src.dpid, l.dst.dpid)))
            self.log('link_discovered', 's%d-s%d%s' % (k + ('' if k in self.attrs else ' (bandwidth/delay not reported yet)',)))
            if self.paths:
                self.recompute('link_up')

    @set_ev_cls(tev.EventLinkDelete)
    def link_del(self, ev):
        l = ev.link
        # Packets must not keep following a rule into a dead link: drop every rule that sends out of its ports,
        # so traffic comes back to the controller and gets a new route (recompute below re-installs known pairs).
        self.del_flows(l.src.dpid, l.src.port_no)
        self.del_flows(l.dst.dpid, l.dst.port_no)
        if self.adj.get(l.src.dpid, {}).pop(l.dst.dpid, None) is not None:
            self.adj.get(l.dst.dpid, {}).pop(l.src.dpid, None)
            self.log('link_lost', 's%d-s%d' % tuple(sorted((l.src.dpid, l.dst.dpid))))
            self.reset_delay(tuple(sorted((l.src.dpid, l.dst.dpid))))
            self.recompute('link_down')

    @set_ev_cls(ofp_event.EventOFPBarrierReply, MAIN_DISPATCHER)
    def barrier_reply(self, ev):
        for w in self.waits:
            w['xids'].discard(ev.msg.xid)
        self.finish_waits()

    @set_ev_cls(ofp_event.EventOFPFlowRemoved, MAIN_DISPATCHER)
    def flow_removed(self, ev):
        """A balanced flow's ingress rule expired (idle) or was deleted: forget the flow, so its next packet is
        balanced afresh. The per-flow sequence number in the cookie makes sure a newer flow is never forgotten."""
        c = ev.msg.cookie
        if c & KIND == LB_COOKIE:
            for k, e in list(self.lb_flows.items()):
                if e['cookie'] == c:
                    del self.lb_flows[k]

    @set_ev_cls(ofp_event.EventOFPFlowStatsReply, MAIN_DISPATCHER)
    def flow_stats(self, ev):
        rows = []
        for s in ev.msg.body:
            if s.priority == 0:
                continue
            m = dict(s.match.items())
            outs = [a.port for i in s.instructions for a in getattr(i, 'actions', []) if hasattr(a, 'port')]
            rows.append({'src': m.get('eth_src'), 'dst': m.get('eth_dst'), 'out': outs,
                         'pkts': s.packet_count, 'bytes': s.byte_count, 'prio': s.priority, 'cookie': s.cookie,
                         'proto': m.get('ip_proto'), 'sport': m.get('tcp_src', m.get('udp_src')),
                         'dport': m.get('tcp_dst', m.get('udp_dst')), 'ipv4': m.get('eth_type') == 0x0800})
        self.flow_cache['s%d' % ev.msg.datapath.id] = rows

    def edge_ports(self, sw):
        return self.sw_ports.get(sw, set()) - set(self.adj.get(sw, {}).values())

    def send(self, sw, port, data):
        dp = self.dps.get(sw)
        if dp:
            p = dp.ofproto_parser
            dp.send_msg(p.OFPPacketOut(datapath=dp, buffer_id=dp.ofproto.OFP_NO_BUFFER,
                                       in_port=dp.ofproto.OFPP_CONTROLLER, data=data,
                                       actions=[p.OFPActionOutput(port)]))

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in(self, ev):
        msg = ev.msg
        sw, in_port = msg.datapath.id, msg.match['in_port']
        if msg.data[12:14] == struct.pack('!H', PROBE_TYPE):   # a delay probe came back: time it, nothing else
            self.probe_in(sw, msg.data, time.time())
            return
        pkt = packet.Packet(msg.data)
        eth, a = pkt.get_protocol(ethernet.ethernet), pkt.get_protocol(arp.arp)
        if in_port not in self.edge_ports(sw) or eth.ethertype not in (0x0806, 0x0800):
            return
        if eth.src not in self.hosts:
            n = int(eth.src[-2:], 16)
            self.hosts[eth.src] = {'id': 'h%d' % n, 'ip': None, 'dpid': sw, 'port': in_port}
            self.log('host_discovered', 'h%d at s%d:%d' % (n, sw, in_port))
        self.hosts[eth.src].update(dpid=sw, port=in_port)
        if a:
            self.hosts[eth.src]['ip'] = a.src_ip
            self.ip2mac[a.src_ip] = eth.src
            if a.opcode == arp.ARP_REQUEST and a.dst_ip in self.ip2mac:  # proxy ARP, no flooding loops
                mac = self.ip2mac[a.dst_ip]
                e = ethernet.ethernet(dst=eth.src, src=mac, ethertype=0x0806)
                r = packet.Packet(); r.add_protocol(e)
                r.add_protocol(arp.arp(opcode=arp.ARP_REPLY, src_mac=mac, src_ip=a.dst_ip,
                                       dst_mac=a.src_mac, dst_ip=a.src_ip))
                r.serialize(); self.send(sw, in_port, r.data)
            elif a.opcode == arp.ARP_REQUEST:  # unknown target: edge ports only
                for s2 in self.dps:
                    for p2 in self.edge_ports(s2):
                        if (s2, p2) != (sw, in_port):
                            self.send(s2, p2, msg.data)
            elif eth.dst in self.hosts:
                self.send(self.hosts[eth.dst]['dpid'], self.hosts[eth.dst]['port'], msg.data)
        elif eth.dst in self.hosts:
            if msg.cookie == CATCH_COOKIE and (eth.src, eth.dst) in self.paths:
                res = True   # a new flow of a pair that already has its route: only the WRR choice is needed
            else:
                res = self.install_pair(eth.src, eth.dst, set())
                if res:
                    self.log('path_installed', '%s-%s: %s' % (self.hosts[eth.src]['id'], self.hosts[eth.dst]['id'],
                             '>'.join('s%d' % n for n in res[0])), '', round(res[1], 3))
            if res and self.lb['enabled'] and pkt.get_protocol(ipv4.ipv4):
                self.lb_assign(eth.src, eth.dst, pkt)
            if res:
                self.send(self.hosts[eth.dst]['dpid'], self.hosts[eth.dst]['port'], msg.data)

    # ---------- API helpers ----------
    def state(self):
        links, seen = [], set()
        for u in self.adj:
            for v in self.adj[u]:
                k = tuple(sorted((u, v)))
                if k not in seen:
                    seen.add(k); at = self.attr(*k)
                    links.append({'a': 's%d' % k[0], 'b': 's%d' % k[1], 'bw': at['bw'], 'delay': at['delay'],
                                  'known': at.get('known', True), 'measured': self.dapplied.get(k),
                                  'delay_used': self.delay(*k)})
        nm = lambda n: 's%d' % n
        return {'metric': self.metric, 'algorithm': self.algo, 'lb': self.lb_info(), 'delay_source': self.delay_source,
                'switches': sorted(nm(n) for n in self.adj), 'links': links,
                'hosts': [{'id': h['id'], 'mac': m, 'ip': h['ip'], 'sw': nm(h['dpid'])} for m, h in self.hosts.items()],
                'paths': [{'src': self.hosts[k[0]]['id'], 'dst': self.hosts[k[1]]['id'],
                           'path': [self.hosts[k[0]]['id']] + [nm(n) for n in v['path']] + [self.hosts[k[1]]['id']],
                           'cost': round(v['cost'], 3), 'expanded': v.get('expanded')} for k, v in self.paths.items() if k[0] < k[1]]}

    def refresh_flows(self):
        self.flow_cache = {}
        for dp in self.dps.values():
            dp.send_msg(dp.ofproto_parser.OFPFlowStatsRequest(dp))
        hub.sleep(0.4)

    def trace(self, src, dst):
        by = {h['id']: (m, h) for m, h in self.hosts.items()}
        if src not in by or dst not in by:
            return []
        self.refresh_flows()
        (sm, sh), (dm, _) = by[src], by[dst]
        sw, path = sh['dpid'], [src, 's%d' % sh['dpid']]
        for _ in range(20):
            rows = [r for r in self.flow_cache.get('s%d' % sw, []) if r['src'] == sm and r['dst'] == dm
                    and r['prio'] == PRIO_BASE]
            if not rows:
                return path + ['<no rule>']
            nxt = [v for v, p in self.adj.get(sw, {}).items() if p == rows[0]['out'][0]]
            if not nxt:
                return path + [dst]
            sw = nxt[0]; path.append('s%d' % sw)
        return path

    # ---------- measured delay: probe packets + OpenFlow echo ----------
    def probe_loop(self):
        while True:
            hub.sleep(PROBE_INTERVAL)
            try:
                self.apply_delays()
                self.probe_round()
            except Exception:
                self.logger.exception('delay probe round failed')

    def probe_round(self):
        """One round: an echo request and a loop probe to every switch, then one probe out of each end of every
        working link, each sent on its own (PROBE_GAP apart)."""
        self.probes['rounds'] += 1
        rnd = {'n': self.probes['rounds'], 't': time.time(), 'sent': 0, 'received': 0}
        self.rounds.append(rnd)
        head = bytes.fromhex(PROBE_DST.replace(':', '')) + bytes.fromhex(PROBE_SRC.replace(':', '')) + \
            struct.pack('!H', PROBE_TYPE)
        pad = lambda d: d + b'\0' * (60 - len(d))
        for u in list(self.dps):
            dp = self.dps.get(u)
            if dp:
                dp.send_msg(dp.ofproto_parser.OFPEchoRequest(dp, data=struct.pack('!d', time.time())))
                hub.sleep(PROBE_GAP)
                self.send(u, dp.ofproto.OFPP_TABLE, pad(head + struct.pack('!QQd', u, 0, time.time())))
                hub.sleep(PROBE_GAP)
        for u in list(self.adj):
            for v in self.neighbors(u):
                if v in self.adj.get(u, {}):
                    self.send(u, self.adj[u][v], pad(head + struct.pack('!QQdI', u, v, time.time(), rnd['n'])))
                    self.probes['sent'] += 1
                    rnd['sent'] += 1
                    hub.sleep(PROBE_GAP)

    @set_ev_cls(ofp_event.EventOFPEchoReply, MAIN_DISPATCHER)
    def echo_reply(self, ev):
        if len(ev.msg.data) == 8:   # ours carry the send time (Ryu's own keep-alive echoes carry nothing)
            rtt = (time.time() - struct.unpack('!d', ev.msg.data)[0]) * 1000
            self.echo.setdefault(ev.msg.datapath.id, deque(maxlen=DELAY_WINDOW)).append(rtt)

    def echo_ms(self, sw):
        e = self.echo.get(sw)
        return statistics.median(e) if e else None

    def loop_ms(self, sw):
        """Base loop time of a switch: the lowest of its recent loop probes (ms)."""
        e = self.loops.get(sw)
        return min(e) if e else None

    def base_delay(self, k, samples=None):
        """Measured delay of link k: lowest probe time minus the two switches' base loop times / 2 (ms), or None."""
        dq = self.dsamples.get(k) if samples is None else samples
        lu, lv = self.loop_ms(k[0]), self.loop_ms(k[1])
        if not dq or lu is None or lv is None:
            return None
        return max(min(x['raw'] for x in dq) - (lu + lv) / 2, 0.0)

    def probe_in(self, v, data, t):
        try:
            u, dst, sent = struct.unpack('!QQd', data[14:38])
        except struct.error:
            return
        if dst == 0:   # a loop probe: controller -> switch -> controller, the baseline subtracted from link probes
            if u == v:
                self.loops.setdefault(v, deque(maxlen=DELAY_WINDOW)).append((t - sent) * 1000)
            return
        k = tuple(sorted((u, v)))
        eu, ev_ = self.loop_ms(u), self.loop_ms(v)
        if dst != v or sent < self.dreset.get(k, 0) or eu is None or ev_ is None:
            return   # came out somewhere unexpected, was sent before the link's settings changed, or no echo yet
        self.probes['received'] += 1
        if len(data) >= 42:   # the round the probe belongs to, for the live sent / received count
            n = struct.unpack('!I', data[38:42])[0]
            for r in reversed(self.rounds):
                if r['n'] == n:
                    r['received'] += 1
                    break
        raw = (t - sent) * 1000
        ms = max(raw - (eu + ev_) / 2, 0.0)
        dq = self.dsamples.setdefault(k, deque(maxlen=DELAY_WINDOW))
        dq.append({'t': t, 'ms': ms, 'raw': raw, 'dir': 's%d>s%d' % (u, v)})
        base = self.base_delay(k)
        self.dseq += 1
        self.dfeed.append({'seq': self.dseq, 't': t, 'link': 's%d-s%d' % k, 'dir': 's%d>s%d' % (u, v),
                           'ms': round(ms, 3), 'raw': round(raw, 3), 'base': round(base, 3),
                           'used': round(self.delay(u, v), 3), 'configured': self.attr(*k)['delay']})
        with open(DELAY_LOG, 'a', newline='') as f:
            csv.writer(f).writerow([datetime.utcnow().isoformat(timespec='milliseconds'), 's%d-s%d' % k,
                                    's%d>s%d' % (u, v), round(ms, 3), round(raw, 3), round(eu, 3), round(ev_, 3),
                                    round(base, 3), self.attr(*k)['delay']])

    def apply_delays(self):
        """Adopt a link's measured median once it has enough samples and has moved past the hysteresis band; if the
        routes are chosen by measured delay, recompute them (logged with its convergence time)."""
        changed = []
        for k, dq in list(self.dsamples.items()):
            if len(dq) < DELAY_MIN_SAMPLES:
                continue
            med = round(self.base_delay(k), 2)   # base delay of the window
            old = self.dapplied.get(k)
            if old is None or abs(med - old) > max(DELAY_HYST_MS, DELAY_HYST_REL * old):
                self.dapplied[k] = med
                changed.append('s%d-s%d %.2f ms (configured %g ms%s)' % (k + (med, self.attr(*k)['delay'],
                               '' if old is None else ', was %.2f' % old)))
        if changed:
            self.log('delay_measured', '; '.join(changed))
            if self.delay_source == 'measured' and self.paths and (self.metric == 'delay' or (
                    self.lb['enabled'] and self.lb['mode'] == 'metric2' and self.metric2() == 'delay')):
                self.recompute('delay_reroute')

    def reset_delay(self, k):
        """A link's settings changed (or it went down): its old samples no longer describe it."""
        self.dsamples.pop(k, None)
        self.dapplied.pop(k, None)
        self.dreset[k] = time.time()

    def delay_report(self):
        links, seen = [], set()
        for u in self.adj:
            for v in self.neighbors(u):
                k = tuple(sorted((u, v)))
                if k in seen:
                    continue
                seen.add(k)
                dq = list(self.dsamples.get(k, []))
                ms = [x['ms'] for x in dq]
                conf = self.attr(*k)['delay']
                med = self.base_delay(k)
                dirs = {}
                for x in dq:
                    dirs.setdefault(x['dir'], []).append(x)
                links.append({
                    'a': 's%d' % k[0], 'b': 's%d' % k[1], 'configured': conf, 'known': self.attr(*k).get('known', True),
                    'measured': med, 'used': self.delay(*k), 'in_use': 'measured' if self.delay_source == 'measured'
                    and k in self.dapplied else 'configured', 'applied': self.dapplied.get(k),
                    'last': ms[-1] if ms else None, 'min': min(ms) if ms else None, 'max': max(ms) if ms else None,
                    'median': statistics.median(ms) if ms else None,
                    'samples': len(ms), 'directions': {d: self.base_delay(k, v) for d, v in dirs.items()},
                    'diff': None if med is None else med - conf,
                    'age_s': round(time.time() - dq[-1]['t'], 1) if dq else None})
        links.sort(key=lambda l: (int(l['a'][1:]), int(l['b'][1:])))
        return {'source': self.delay_source, 'metric': self.metric, 'interval_s': PROBE_INTERVAL,
                'window': DELAY_WINDOW, 'min_samples': DELAY_MIN_SAMPLES,
                'hysteresis': {'ms': DELAY_HYST_MS, 'relative': DELAY_HYST_REL}, 'probes': self.probes,
                'echo': {'s%d' % n: self.echo_ms(n) for n in sorted(self.dps)},
                'loop': {'s%d' % n: self.loop_ms(n) for n in sorted(self.dps)}, 'links': links,
                'log': 'logs/delays.csv'}


class Api(ControllerBase):
    def __init__(self, req, link, data, **cfg):
        super().__init__(req, link, data, **cfg)
        self.a = data['app']

    def js(self, obj, status=200):
        return Response(content_type='application/json', body=json.dumps(obj).encode(), status=status)

    @route('api', '/api/state', methods=['GET'])
    def state(self, req, **k):
        return self.js(self.a.state())

    @route('api', '/api/log', methods=['GET'])
    def log(self, req, **k):
        return self.js(list(self.a.event_log))

    @route('api', '/api/flows', methods=['GET'])
    def flows(self, req, **k):
        self.a.refresh_flows()
        return self.js(self.a.flow_cache)

    @route('api', '/api/trace', methods=['GET'])
    def trace(self, req, **k):
        return self.js({'path': self.a.trace(req.GET.get('src'), req.GET.get('dst'))})

    @route('api', '/api/metric', methods=['POST'])
    def metric(self, req, **k):
        m = json.loads(req.body).get('metric')
        if m not in METRICS:
            return self.js({'error': 'metric must be one of %s' % (METRICS,)}, 400)
        self.a.metric = m
        self.a.recompute('metric_change')
        return self.js({'ok': True, 'metric': m})

    @route('api', '/api/steps', methods=['GET'])
    def steps(self, req, **k):
        """Step-by-step run of the selected algorithm: ?src=&dst= take switches (s1) or discovered hosts (h1)."""
        ends = []
        for q in (req.GET.get('src', ''), req.GET.get('dst', '')):
            h = next((x for x in self.a.hosts.values() if x['id'] == q), None)
            n = h['dpid'] if h else int(q[1:]) if q[:1] == 's' and q[1:].isdigit() else None
            if n not in self.a.adj:
                return self.js({'error': 'unknown switch or host: %r' % q}, 400)
            ends.append(n)
        return self.js(self.a.explain(*ends))

    @route('api', '/api/algorithm', methods=['POST'])
    def algorithm(self, req, **k):
        m = json.loads(req.body).get('algorithm')
        if m not in ALGOS:
            return self.js({'error': 'algorithm must be one of %s' % (ALGOS,)}, 400)
        self.a.algo = m
        self.a.recompute('algorithm_change')
        return self.js({'ok': True, 'algorithm': m})

    @route('api', '/api/link', methods=['POST'])
    def link_change(self, req, **k):  # not "link": Ryu's ControllerBase sets self.link, which would hide it
        b = json.loads(req.body)
        key = tuple(sorted((int(b['a'][1:]), int(b['b'][1:]))))
        at = self.a.attrs.setdefault(key, {'bw': UNKNOWN['bw'], 'delay': UNKNOWN['delay']})
        at['bw'], at['delay'] = float(b.get('bw', at['bw'])), float(b.get('delay', at['delay']))
        self.a.reset_delay(key)   # until it is measured again, the link is costed by its new configured delay
        self.a.recompute('link_change')
        return self.js({'ok': True, 'attrs': at})

    @route('api', '/api/linkinfo', methods=['POST'])
    def link_info(self, req, **k):
        """run_topo.py reports the real bandwidth (Mbps) and delay (ms) of every switch-to-switch link: at start-up,
        every few seconds, and right after a link is added or changed. Routes are recomputed only if a value changed."""
        changed = []
        for l in json.loads(req.body).get('links', []):
            key = tuple(sorted((int(l['a'][1:]), int(l['b'][1:]))))
            new = {'bw': float(l['bw']), 'delay': float(l['delay'])}
            if self.a.attrs.get(key) != new:
                if key in self.a.attrs and self.a.attrs[key].get('delay') != new['delay']:
                    self.a.reset_delay(key)
                self.a.attrs[key] = new
                changed.append('s%d-s%d %gMbps %gms' % (key + (new['bw'], new['delay'])))
        if changed:
            self.a.log('link_info', '; '.join(changed))
            if self.a.paths:
                self.a.recompute('link_info')
        return self.js({'ok': True, 'changed': len(changed)})

    @route('api', '/api/lb', methods=['GET'])
    def lb_get(self, req, **k):
        """Load management state; with ?src=h1&dst=h4 also that pair's WRR paths and flows (&stats=1: counters)."""
        if not req.GET.get('src'):
            return self.js(self.a.lb_info())
        r = self.a.lb_view(req.GET['src'], req.GET.get('dst', ''), req.GET.get('stats') == '1')
        return self.js(r, 400 if 'error' in r else 200)

    @route('api', '/api/lb', methods=['POST'])
    def lb_set(self, req, **k):
        """{"enabled": true|false, "mode": "wrr"|"random"|"metric2"|"second", "metric2": "hop"|"capacity"|"delay" (not the routing metric),
        "k": 2-8 paths per pair, "stretch": longest third-or-later path, as a multiple of the shortest}"""
        b = json.loads(req.body or b'{}')
        if b.get('reset'):
            self.a.lb_reset()
            return self.js(dict(self.a.lb_info(), ok=True))
        try:
            self.a.set_lb(b.get('enabled'), b.get('k'), b.get('stretch'), b.get('mode'), b.get('metric2'))
        except (TypeError, ValueError) as e:
            return self.js({'error': str(e)}, 400)
        return self.js(dict(self.a.lb_info(), ok=True))

    @route('api', '/api/delays', methods=['GET'])
    def delays(self, req, **k):
        """Measured delay report: per link the configured and measured delay, samples, spread, and which one is used."""
        return self.js(self.a.delay_report())

    @route('api', '/api/delays', methods=['POST'])
    def delays_set(self, req, **k):
        """{"source": "measured" | "configured"}: which delay the 'delay' metric uses."""
        src = json.loads(req.body or b'{}').get('source')
        if src not in DELAY_SOURCES:
            return self.js({'error': 'source must be one of %s' % (DELAY_SOURCES,)}, 400)
        if src != self.a.delay_source:
            self.a.delay_source = src
            self.a.log('delay_source', src)
            if self.a.paths:
                self.a.recompute('delay_source_change')
        return self.js(dict(self.a.delay_report(), ok=True))

    @route('api', '/api/delays/live', methods=['GET'])
    def delays_live(self, req, **k):
        """Live feed: probe receipts with seq > ?since= (at most 2000), the last probe rounds' sent / received counts,
        and the probe totals. Times are Unix seconds from the controller's clock."""
        a = self.a
        since = int(req.GET.get('since') or 0)
        rows = [r for r in a.dfeed if r['seq'] > since][-2000:]
        now = time.time()
        return self.js({'now': now, 'seq': a.dseq, 'samples': rows, 'probes': a.probes, 'interval_s': PROBE_INTERVAL,
                        'rounds': [dict(r, done=now - r['t'] > 1.0) for r in a.rounds]})
