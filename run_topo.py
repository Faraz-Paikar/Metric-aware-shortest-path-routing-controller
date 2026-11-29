#!/usr/bin/env python3
"""Start a Mininet network from a topology JSON (state/last_topology.json by default) and
expose a tiny command API on 127.0.0.1:8090 (ping, iperf3, link change, link up/down)."""
import argparse, json, os, re, signal, sys, threading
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
    net.addLink(l['a'], l['b'], **kw)
net.start()
lock = threading.Lock()


def run(c):
    a = lambda k: net.get(c[k])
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
