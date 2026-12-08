#!/usr/bin/env python3
"""Start a Mininet network from a topology JSON (state/last_topology.json by default) and
expose a tiny command API on 127.0.0.1:8090 (ping, iperf3, load test, link change, link up/down, tcdelay)."""
import argparse, json, os, re, signal, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from mininet.link import TCLink
from mininet.log import setLogLevel
from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController

ROOT = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument('--topo', default=os.path.join(ROOT, 'state', 'last_topology.json'))
ap.add_argument('--ctrl-ip', default='127.0.0.1'); ap.add_argument('--ctrl-port', type=int, default=6653)
args = ap.parse_args()
setLogLevel('info')
t = json.load(open(args.topo))
net = Mininet(controller=None, switch=OVSSwitch, link=TCLink, autoSetMacs=False)
net.addController('c0', controller=RemoteController, ip=args.ctrl_ip, port=args.ctrl_port)
for s in t['switches']:
    net.addSwitch(s['id'], dpid='%016x' % int(s['id'][1:]), protocols='OpenFlow13')
for h in t['hosts']:
    n = int(h['id'][1:]); net.addHost(h['id'], mac='00:00:00:00:00:%02x' % n, ip='10.0.0.%d/24' % n)
for l in t['links']:
    kw = {}
    if l['a'][0] == 's' and l['b'][0] == 's':
        if l.get('bw'): kw['bw'] = float(l['bw'])
        if l.get('delay') is not None: kw['delay'] = '%gms' % float(l['delay'])
    # Port numbers given by a Mininet standard topology (mininet_topos.py), so the switch is wired as `mn` wires it
    if l.get('port_a') is not None: kw['port1'] = int(l['port_a'])
    if l.get('port_b') is not None: kw['port2'] = int(l['port_b'])
    net.addLink(l['a'], l['b'], **kw)
net.start()
lock = threading.Lock()

# The controller learns a host only from a packet the host sends. Hosts stay silent until
# someone pings, so the dashboard would show 0 hosts. Once the controller has found every
# switch-to-switch link (so it can tell host ports from inter-switch ports), each host the
# controller doesn't know yet sends one gratuitous ARP. This repeats if the controller restarts.
GARP = ("import socket,sys;m=bytes.fromhex(sys.argv[2].replace(':',''));i=socket.inet_aton(sys.argv[3]);"
        "s=socket.socket(socket.AF_PACKET,socket.SOCK_RAW);s.bind((sys.argv[1],0));"
        "s.send(b'\\xff'*6+m+b'\\x08\\x06'+bytes.fromhex('0001080006040001')+m+i+b'\\x00'*6+i)")
SW_LINKS = sum(1 for l in t['links'] if l['a'][0] == 's' and l['b'][0] == 's')


def announce_hosts():
    import time, urllib.request
    while True:
        try:
            st = json.load(urllib.request.urlopen('http://%s:8081/api/state' % args.ctrl_ip, timeout=2))
            known = {h['id'] for h in st.get('hosts', [])}
            report_links()
            if len(st.get('links', [])) >= SW_LINKS:
                for h in net.hosts:
                    if h.name not in known:
                        with lock:
                            h.cmd("python3 -c \"%s\" %s %s %s" % (GARP, h.defaultIntf(), h.MAC(), h.IP()))
        except Exception:
            pass  # controller not up yet
        time.sleep(3)


threading.Thread(target=announce_hosts, daemon=True).start()


LINK_OPTS = {tuple(sorted((l['a'], l['b']))): l for l in t['links']}


def report_links():
    """Tell the controller the real bandwidth and delay of every switch-to-switch link, so a link it discovers
    (including one added while the network runs) is costed by its real values, not a guess. Same defaults as
    the controller uses for a topology-file link without values (100 Mbps, 1 ms)."""
    import urllib.request
    links = [{'a': a, 'b': b, 'bw': float(o.get('bw') or 100), 'delay': float(1 if o.get('delay') is None else o['delay'])}
             for (a, b), o in LINK_OPTS.items() if a[0] == 's' and b[0] == 's']
    try:
        urllib.request.urlopen(urllib.request.Request('http://%s:8081/api/linkinfo' % args.ctrl_ip,
                               data=json.dumps({'links': links}).encode(), headers={'Content-Type': 'application/json'}),
                               timeout=2).read()
    except Exception:
        pass  # controller not up yet; the announce loop reports again


def ping_all():
    """Ping every host from every other host. Destinations are pinged in parallel from each source;
    a failed pair is retried once, because the very first packet of a pair waits for the controller."""
    hosts = sorted(net.hosts, key=lambda h: int(h.name[1:]))
    res = []
    for s in hosts:
        others = [d for d in hosts if d is not s]
        if not others:
            continue
        script = ' '.join("(r=$(ping -c1 -W1 %s | grep -o 'time=[0-9.]*'); echo %s ${r:-fail}) &" % (d.IP(), d.name)
                          for d in others) + ' wait'
        got = dict(line.split(None, 1) for line in s.cmd(script).splitlines() if line.strip() and line.split()[0] in
                   {d.name for d in others} and len(line.split()) == 2)
        for d in others:
            r = got.get(d.name, 'fail')
            if r == 'fail':
                m = re.search(r'time=([\d.]+)', s.cmd('ping -c1 -W2 %s' % d.IP()))
                r = 'time=' + m.group(1) if m else 'fail'
            res.append({'src': s.name, 'dst': d.name, 'ok': r != 'fail', 'ms': float(r[5:]) if r != 'fail' else None})
    ok = sum(1 for r in res if r['ok'])
    lines = ['*** Ping all: %d/%d pairs reachable (%d%% dropped)' % (ok, len(res), round(100 * (len(res) - ok) / max(len(res), 1)))]
    for s in hosts:
        row = [r for r in res if r['src'] == s.name]
        lines.append('%s -> %s' % (s.name, ' '.join(r['dst'] if r['ok'] else 'X' for r in row)))
    return {'ok': bool(res) and ok == len(res), 'results': res, 'reachable': ok, 'total': len(res), 'out': '\n'.join(lines)}


def trace(src, dst):
    """Trace the route src -> dst through the switches' OpenFlow rules, hop by hop.
    The switches forward on MAC addresses and never lower the IP TTL, so an IP traceroute only
    ever shows one hop; the real route is in the flow tables, so that is what is walked here."""
    first = src.cmd('ping -c1 -W2 %s' % dst.IP())    # makes sure the controller has installed the pair
    rtt = re.search(r'time=([\d.]+)', first)
    tp = src.cmd('timeout 8 tracepath -n -m 8 %s' % dst.IP())   # before reading the rules, so their counters include it
    smac, dmac = src.MAC(), dst.MAC()
    hops, prev_intf = [], src.defaultIntf()
    link = prev_intf.link
    node_intf = link.intf2 if link.intf1 is prev_intf else link.intf1
    for _ in range(64):
        sw, in_intf = node_intf.node, node_intf
        if sw.name[0] != 's':
            break
        flows = subprocess.run(['ovs-ofctl', '-O', 'OpenFlow13', 'dump-flows', sw.name, 'dl_src=%s,dl_dst=%s' % (smac, dmac)],
                               capture_output=True, text=True).stdout
        # only the pair's shortest-path rule (cookie 0x5d), not the per-flow load-balancing rules (cookie ...015d)
        m = re.search(r'cookie=0x5d,.*?n_packets=(\d+).*?actions=output:(\d+)', flows)
        hop = {'sw': sw.name, 'in': sw.ports.get(in_intf)}
        if not m:
            hop['error'] = 'no rule for %s -> %s on %s' % (src.name, dst.name, sw.name)
            hops.append(hop)
            break
        out_port = int(m.group(2))
        out_intf = next((i for i, p in sw.ports.items() if p == out_port), None)
        if out_intf is None or out_intf.link is None:
            hop['error'] = 'output port %d on %s is not connected' % (out_port, sw.name)
            hops.append(hop)
            break
        l = out_intf.link
        node_intf = l.intf2 if l.intf1 is out_intf else l.intf1
        nxt = node_intf.node.name
        opts = LINK_OPTS.get(tuple(sorted((sw.name, nxt))), {})
        hop.update(out=out_port, next=nxt, pkts=int(m.group(1)), bw=opts.get('bw'), delay=opts.get('delay'))
        hops.append(hop)
        if nxt == dst.name or nxt[0] == 'h' or any(h['sw'] == nxt for h in hops):
            break
    done = bool(hops) and hops[-1].get('next') == dst.name
    lines = ['*** Trace %s (%s) -> %s (%s), through the OpenFlow rules:' % (src.name, src.IP(), dst.name, dst.IP())]
    for i, h in enumerate(hops, 1):
        if 'error' in h:
            lines.append('%2d  %-4s in port %s: %s' % (i, h['sw'], h['in'], h['error']))
        else:
            extra = (', link %gM %gms' % (h['bw'], h['delay'])) if h.get('bw') else ''
            lines.append('%2d  %-4s in port %s -> out port %s -> %s  (%d packets matched%s)' %
                         (i, h['sw'], h['in'], h['out'], h['next'], h['pkts'], extra))
    lines.append('Reached %s.' % dst.name if done else 'Did not reach %s.' % dst.name)
    lines += ['', '*** IP view (tracepath). The switches are layer 2 and do not lower the TTL, so the',
              '*** destination answers at hop 1 even though the packets crossed %d switches:' % len(hops), tp.strip()]
    return {'ok': done, 'path': [src.name] + [h['sw'] for h in hops] + ([dst.name] if done else []),
            'hops': hops, 'rtt': float(rtt.group(1)) if rtt else None, 'out': '\n'.join(lines)}


# Load test: many UDP flows of large packets from one host to another. Each flow has its own source port, so the
# controller sees it as a new flow and (with load balancing on) gives it the next path in its weighted round robin.
LB_SEND = r"""
import json, socket, sys, time
dst, port, flows, count, size, rate = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), float(sys.argv[6])
payload = bytes(size)
socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(flows)]
sent = [0] * flows
for i, s in enumerate(socks):       # first packet of each flow, then a pause: the controller installs the flow's path
    s.sendto(payload, (dst, port)); sent[i] += 1; time.sleep(0.05)
gap, t = (size + 42) * 8 / (rate * 1e6), time.time()   # pace the rest at `rate` Mbps (frame = payload + 42 header bytes)
for n in range(1, count):
    for i, s in enumerate(socks):
        s.sendto(payload, (dst, port)); sent[i] += 1
        t += gap
        wait = t - time.time()      # computed once: checking and then recomputing can go negative on a busy machine
        if wait > 0:
            time.sleep(wait)
print(json.dumps({'ports': [s.getsockname()[1] for s in socks], 'sent': sent}))
"""
LB_RECV = r"""
import json, os, socket, sys, time
port, out, idle = int(sys.argv[1]), sys.argv[2], 1.5
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('', port)); s.settimeout(0.25)
got, first, last, end = {}, None, None, time.time() + 60
while time.time() < end and not (last and time.time() - last > idle):
    try:
        data, (ip, sp) = s.recvfrom(65535)
    except socket.timeout:
        continue
    last = time.time(); first = first or last
    g = got.setdefault(str(sp), [0, 0]); g[0] += 1; g[1] += len(data)
json.dump({'flows': got, 'secs': (last - first) if first else 0}, open(out + '.tmp', 'w')); os.rename(out + '.tmp', out)
"""
LB_DIR = '/tmp/sdn_lb'
os.makedirs(LB_DIR, exist_ok=True)
for name, code in (('send.py', LB_SEND), ('recv.py', LB_RECV)):
    with open(os.path.join(LB_DIR, name), 'w') as f:
        f.write(code)


def lb_test(src, dst, flows=24, count=50, size=1472, rate=20.0, port=5001):
    """Send `flows` UDP flows of `count` packets each, `size` bytes of payload per packet (1472 = the largest that
    fits a 1500-byte IP packet, so 1514 bytes on the wire), from src to dst, and count what arrives per flow."""
    flows, count, size, rate = max(1, min(int(flows), 64)), max(1, min(int(count), 5000)), max(18, min(int(size), 1472)), max(0.1, float(rate))
    src.cmd('ping -c1 -W2 %s' % dst.IP())      # make sure both hosts are known and the pair has its route
    out = os.path.join(LB_DIR, 'recv_%s.json' % dst.name)
    dst.cmd('rm -f %s; python3 %s/recv.py %d %s >/dev/null 2>&1 &' % (out, LB_DIR, port, out))
    time.sleep(0.4)
    t0 = time.time()
    raw = src.cmd('python3 %s/send.py %s %d %d %d %d %g' % (LB_DIR, dst.IP(), port, flows, count, size, rate))
    try:
        sent = json.loads(raw.strip().splitlines()[-1])
    except (ValueError, IndexError):
        dst.cmd('pkill -f %s/recv.py' % LB_DIR)
        return {'ok': False, 'error': 'the sender failed: %s' % raw.strip()[-300:]}
    secs = time.time() - t0
    for _ in range(80):                         # the receiver stops 1.5 s after the last packet
        if os.path.exists(out):
            break
        time.sleep(0.1)
    try:
        got = json.load(open(out))
    except (OSError, ValueError):
        got = {'flows': {}, 'secs': 0}
    rows = []
    for p, n in zip(sent['ports'], sent['sent']):
        g = got['flows'].get(str(p), [0, 0])
        rows.append({'sport': p, 'dport': port, 'sent': n, 'recv': g[0], 'recv_bytes': g[1]})
    tx, rx = sum(r['sent'] for r in rows), sum(r['recv'] for r in rows)
    frame = size + 42
    lines = ['*** Load test %s (%s) -> %s (%s): %d UDP flows x %d packets, %d-byte payload = %d-byte IP packets, %d bytes on the wire'
             % (src.name, src.IP(), dst.name, dst.IP(), flows, count, size, size + 28, frame),
             '*** paced at %g Mbps in total; sent %d packets (%.2f MB) in %.2f s, %d arrived (%.1f%% lost)'
             % (rate, tx, tx * frame / 1e6, secs, rx, 100.0 * (tx - rx) / max(tx, 1)),
             '', ' flow  src port -> dst port   sent   arrived']
    for i, r in enumerate(rows, 1):
        lines.append('%5d  %8d -> %-8d %6d   %7d' % (i, r['sport'], r['dport'], r['sent'], r['recv']))
    return {'ok': rx > 0, 'flows': rows, 'sent': tx, 'received': rx, 'size': {'data': size, 'ip': size + 28, 'frame': frame},
            'secs': round(secs, 2), 'rate': rate, 'out': '\n'.join(lines)}


def run(c):
    a = lambda k: net.get(c[k])
    if c['op'] == 'pingall':
        return ping_all()
    if c['op'] == 'trace':
        return trace(a('src'), a('dst'))
    if c['op'] == 'lbtest':
        return lb_test(a('src'), a('dst'), c.get('flows', 24), c.get('count', 50), c.get('size', 1472), c.get('rate', 20))
    if c['op'] == 'ping':
        out = a('src').cmd('ping -c %d -W 1 %s' % (c.get('count', 3), a('dst').IP()))
        m = re.search(r'(\d+) received', out)
        return {'ok': bool(m and int(m.group(1)) > 0), 'out': out}
    if c['op'] == 'iperf3':
        a('dst').cmd('pkill iperf3; iperf3 -s -D'); out = a('src').cmd('iperf3 -c %s -t 3' % a('dst').IP())
        return {'ok': 'receiver' in out, 'out': out}
    if c['op'] == 'link':
        for l in net.linksBetween(a('a'), a('b')):
            for i in (l.intf1, l.intf2):
                i.config(bw=float(c['bw']), delay='%gms' % float(c['delay']))
        LINK_OPTS.setdefault(tuple(sorted((c['a'], c['b']))), {}).update(bw=float(c['bw']), delay=float(c['delay']))
        report_links()
        return {'ok': True}
    if c['op'] == 'tcdelay':
        # Change a link's delay with tc only, WITHOUT telling the controller (no /api/linkinfo report, and the
        # periodic report keeps the old value). Like an instructor running tc by hand: the controller can only
        # notice it by measuring. The bandwidth is kept.
        k = tuple(sorted((c['a'], c['b'])))
        bw = float(LINK_OPTS.get(k, {}).get('bw') or 100)
        for l in net.linksBetween(a('a'), a('b')):
            for i in (l.intf1, l.intf2):
                i.config(bw=bw, delay='%gms' % float(c['delay']))
        return {'ok': True}
    if c['op'] == 'addlink':  # add a switch-to-switch link to the running network
        sa, sb = a('a'), a('b')
        if net.linksBetween(sa, sb):
            return {'ok': False, 'error': '%s and %s are already linked' % (c['a'], c['b'])}
        l = net.addLink(sa, sb, bw=float(c['bw']), delay='%gms' % float(c['delay']))
        sa.attach(l.intf1); sb.attach(l.intf2)
        LINK_OPTS[tuple(sorted((c['a'], c['b'])))] = {'a': c['a'], 'b': c['b'], 'bw': float(c['bw']), 'delay': float(c['delay'])}
        report_links()
        return {'ok': True}
    if c['op'] == 'dellink':  # remove a link added with addlink
        sa, sb = a('a'), a('b')
        for l in net.linksBetween(sa, sb):
            sa.detach(l.intf1 if l.intf1.node is sa else l.intf2); sb.detach(l.intf2 if l.intf2.node is sb else l.intf1)
            net.delLink(l)
        LINK_OPTS.pop(tuple(sorted((c['a'], c['b']))), None)
        return {'ok': True}
    if c['op'] == 'state':
        net.configLinkStatus(c['a'], c['b'], 'up' if c['up'] else 'down'); return {'ok': True}
    return {'ok': False, 'error': 'unknown op'}


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            with lock:
                r = run(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        except Exception as e:
            r = {'ok': False, 'error': str(e)}
        b = json.dumps(r).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)

    def log_message(self, *a): pass


signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
try:
    HTTPServer(('127.0.0.1', 8090), H).serve_forever()
finally:
    net.stop()
