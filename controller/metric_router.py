"""Metric-aware shortest-path routing controller (Ryu, OpenFlow 1.3).
Discovery -> Dijkstra under hop / capacity / delay cost -> per-pair flow rules.
REST API on the Ryu WSGI port (8081) is used by the dashboard and the test script."""
import csv, heapq, json, os, time
from collections import deque
from datetime import datetime
from ryu.app.wsgi import ControllerBase, WSGIApplication, route
from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, set_ev_cls
from ryu.lib import hub
from ryu.lib.packet import arp, ethernet, packet
from ryu.ofproto import ofproto_v1_3
from ryu.topology import event as tev
from webob import Response

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOPO_FILE = os.environ.get('TOPO_FILE', os.path.join(ROOT, 'state', 'last_topology.json'))
LOG_FILE = os.path.join(ROOT, 'logs', 'events.csv')
REF_BW = 1000.0  # capacity cost = REF_BW / bw (Mbps)
METRICS = ('hop', 'capacity', 'delay')


class MetricRouter(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {'wsgi': WSGIApplication}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.dps, self.adj, self.sw_ports = {}, {}, {}  # adj[u][v] = port on u toward v
        self.hosts, self.ip2mac = {}, {}                # mac -> {id, ip, dpid, port}
        self.paths = {}                                 # (src_mac, dst_mac) -> {path, cost}
        self.metric, self.attrs = 'hop', self.load_attrs()
        self.flow_cache, self.waits, self.event_log = {}, [], deque(maxlen=300)
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, 'w', newline='') as f:
            csv.writer(f).writerow(['ts', 'event', 'metric', 'conv_ms', 'total_cost', 'detail'])
        kw['wsgi'].register(Api, {'app': self})

    # ---------- cost model + Dijkstra (the "core mechanism") ----------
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
        return self.attrs.get(tuple(sorted((u, v))), {'bw': 100.0, 'delay': 1.0})

    def cost(self, u, v):
        a = self.attr(u, v)
        if self.metric == 'hop':
            return 1.0
        return REF_BW / a['bw'] if self.metric == 'capacity' else max(a['delay'], 0.001)

    def dijkstra(self, src, dst):
        dist, prev, pq, seen = {src: 0.0}, {}, [(0.0, src)], set()
        while pq:
            d, u = heapq.heappop(pq)
            if u in seen:
                continue
            seen.add(u)
            if u == dst:
                break
            for v in sorted(self.adj.get(u, {})):
                nd = d + self.cost(u, v)
                if nd < dist.get(v, 1e18) - 1e-9:
                    dist[v], prev[v] = nd, u
                    heapq.heappush(pq, (nd, v))
        if dst not in dist:
            return None
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        return path[::-1], dist[dst]

    # ---------- rule installation ----------
    def add_flow(self, sw, sm, dm, port):
        dp = self.dps.get(sw)
        if not dp:
            return
        p = dp.ofproto_parser
        dp.send_msg(p.OFPFlowMod(datapath=dp, priority=10, match=p.OFPMatch(eth_src=sm, eth_dst=dm),
                                 instructions=[p.OFPInstructionActions(dp.ofproto.OFPIT_APPLY_ACTIONS,
                                                                       [p.OFPActionOutput(port)])]))

    def del_flow(self, sw, sm, dm):
        dp = self.dps.get(sw)
        if dp:
            p, o = dp.ofproto_parser, dp.ofproto
            dp.send_msg(p.OFPFlowMod(datapath=dp, command=o.OFPFC_DELETE, out_port=o.OFPP_ANY,
                                     out_group=o.OFPG_ANY, match=p.OFPMatch(eth_src=sm, eth_dst=dm)))

    def install_pair(self, sm, dm, touched):
        s, d = self.hosts[sm], self.hosts[dm]
        res, old = self.dijkstra(s['dpid'], d['dpid']), self.paths.get((sm, dm))
        for sw in (old['path'] if old else []):
            if not res or sw not in res[0]:
                self.del_flow(sw, sm, dm); self.del_flow(sw, dm, sm); touched.add(sw)
        if not res:
            self.paths.pop((sm, dm), None); self.paths.pop((dm, sm), None)
            return None
        path, c = res
        self.paths[(sm, dm)] = {'path': path, 'cost': c}
        self.paths[(dm, sm)] = {'path': path[::-1], 'cost': c}
        for i, sw in enumerate(path):
            self.add_flow(sw, sm, dm, self.adj[sw][path[i + 1]] if i + 1 < len(path) else d['port'])
            self.add_flow(sw, dm, sm, self.adj[sw][path[i - 1]] if i > 0 else s['port'])
            touched.add(sw)
        return res

    def recompute(self, reason):
        t0, touched = time.time(), set()
        for sm, dm in sorted(k for k in self.paths if k[0] < k[1]):
            self.install_pair(sm, dm, touched)
        self.barrier(touched, reason, t0)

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
            self.log('link_discovered', 's%d-s%d' % tuple(sorted((l.src.dpid, l.dst.dpid))))
            if self.paths:
                self.recompute('link_up')

    @set_ev_cls(tev.EventLinkDelete)
    def link_del(self, ev):
        l = ev.link
        if self.adj.get(l.src.dpid, {}).pop(l.dst.dpid, None) is not None:
            self.adj.get(l.dst.dpid, {}).pop(l.src.dpid, None)
            self.log('link_lost', 's%d-s%d' % tuple(sorted((l.src.dpid, l.dst.dpid))))
            self.recompute('link_down')

    @set_ev_cls(ofp_event.EventOFPBarrierReply, MAIN_DISPATCHER)
    def barrier_reply(self, ev):
        for w in self.waits:
            w['xids'].discard(ev.msg.xid)
        self.finish_waits()

    @set_ev_cls(ofp_event.EventOFPFlowStatsReply, MAIN_DISPATCHER)
    def flow_stats(self, ev):
        rows = []
        for s in ev.msg.body:
            if s.priority == 0:
                continue
            m = dict(s.match.items())
            outs = [a.port for i in s.instructions for a in getattr(i, 'actions', []) if hasattr(a, 'port')]
            rows.append({'src': m.get('eth_src'), 'dst': m.get('eth_dst'), 'out': outs,
                         'pkts': s.packet_count, 'prio': s.priority})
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
            res = self.install_pair(eth.src, eth.dst, set())
            if res:
                self.send(self.hosts[eth.dst]['dpid'], self.hosts[eth.dst]['port'], msg.data)
                self.log('path_installed', '%s-%s: %s' % (self.hosts[eth.src]['id'], self.hosts[eth.dst]['id'],
                         '>'.join('s%d' % n for n in res[0])), '', round(res[1], 3))

    # ---------- API helpers ----------
    def state(self):
        links, seen = [], set()
        for u in self.adj:
            for v in self.adj[u]:
                k = tuple(sorted((u, v)))
                if k not in seen:
                    seen.add(k); at = self.attr(*k)
                    links.append({'a': 's%d' % k[0], 'b': 's%d' % k[1], 'bw': at['bw'], 'delay': at['delay']})
        nm = lambda n: 's%d' % n
        return {'metric': self.metric, 'switches': sorted(nm(n) for n in self.adj), 'links': links,
                'hosts': [{'id': h['id'], 'mac': m, 'ip': h['ip'], 'sw': nm(h['dpid'])} for m, h in self.hosts.items()],
                'paths': [{'src': self.hosts[k[0]]['id'], 'dst': self.hosts[k[1]]['id'],
                           'path': [self.hosts[k[0]]['id']] + [nm(n) for n in v['path']] + [self.hosts[k[1]]['id']],
                           'cost': round(v['cost'], 3)} for k, v in self.paths.items() if k[0] < k[1]]}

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
            rows = [r for r in self.flow_cache.get('s%d' % sw, []) if r['src'] == sm and r['dst'] == dm]
            if not rows:
                return path + ['<no rule>']
            nxt = [v for v, p in self.adj.get(sw, {}).items() if p == rows[0]['out'][0]]
            if not nxt:
                return path + [dst]
            sw = nxt[0]; path.append('s%d' % sw)
        return path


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

    @route('api', '/api/link', methods=['POST'])
    def link_change(self, req, **k):  # not "link": Ryu's ControllerBase sets self.link, which would hide it
        b = json.loads(req.body)
        key = tuple(sorted((int(b['a'][1:]), int(b['b'][1:]))))
        at = self.a.attrs.setdefault(key, {'bw': 100.0, 'delay': 1.0})
        at['bw'], at['delay'] = float(b.get('bw', at['bw'])), float(b.get('delay', at['delay']))
        self.a.recompute('link_change')
        return self.js({'ok': True, 'attrs': at})
