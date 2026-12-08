#!/usr/bin/env python3
"""Dashboard: run with `sudo python3 dashboard/app.py` (Mininet and MiniEdit need root)."""
import base64, glob, json, os, re, shutil, signal, subprocess, sys, threading, time, urllib.request
from flask import Flask, jsonify, request, send_from_directory

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATE, TOPOS, LOGS = (os.path.join(ROOT, d) for d in ('state', 'topologies', 'logs'))
LAST = os.path.join(STATE, 'last_topology.json')
HIST = os.path.join(STATE, 'history')
HIST_MAX = 40
PROTECTED = ('default', 'original')  # built-in topologies: never deleted or overwritten from the dashboard
CTL, NET = 'http://127.0.0.1:8081/api/', 'http://127.0.0.1:8090/cmd'
HOME = os.path.expanduser('~' + os.environ.get('SUDO_USER', ''))
app, procs = Flask(__name__), {}
SAFE = re.compile(r'[A-Za-z0-9_-]{1,40}')
ETH_HDR = 14  # Ethernet header bytes added to every IP packet on the wire (no VLAN tag, FCS not counted)
sys.path.insert(0, ROOT)
import mininet_topos  # noqa: E402  Mininet's standard topologies (mininet.topo / mininet.topolib)


def miniedit_path():
    cands = [os.environ.get('MINIEDIT', ''), os.path.join(ROOT, 'tools', 'minieditBetter.py'),
             os.path.join(ROOT, 'minieditBetter.py'), os.path.join(ROOT, 'miniedit.py'),
             os.path.join(HOME, 'miniedit.py'), os.path.join(HOME, 'mininet/examples/miniedit.py'),
             shutil.which('miniedit') or '']
    return next((c for c in cands if c and os.path.exists(c)), None)


def where(path):
    """A path plus how to find it from Windows Explorer when running under WSL."""
    path = os.path.abspath(path)
    m = re.match(r'^/mnt/([a-zA-Z])(/.*)?$', path)
    win = ''
    if m:
        win = m.group(1).upper() + ':' + (m.group(2) or '/').replace('/', '\\')
    elif os.environ.get('WSL_DISTRO_NAME') and path.startswith('/'):
        win = '\\\\wsl.localhost\\' + os.environ['WSL_DISTRO_NAME'] + path.replace('/', '\\')
    return {'path': path, 'windows': win}


def ago(t):
    s = max(0, int(time.time() - t))
    return ('%ds' % s if s < 60 else '%d min' % (s // 60) if s < 3600 else
            '%d h' % (s // 3600) if s < 86400 else '%d days' % (s // 86400)) + ' ago'


def mn_files():
    """Every MiniEdit .mn file in the usual places, newest first (topologies/ is where MiniEdit saves by default)."""
    dirs = (TOPOS, ROOT, HOME, os.path.join(HOME, 'mininet/examples'), '/root', os.getcwd())
    seen, out = set(), []
    for d in dirs:
        for f in glob.glob(os.path.join(d, '*.mn')):
            f = os.path.abspath(f)
            if f in seen:
                continue
            seen.add(f)
            t = os.path.getmtime(f)
            out.append(dict(where(f), name=os.path.basename(f), mtime=t, age=ago(t)))
    return sorted(out, key=lambda x: -x['mtime'])


def miniedit_icons():
    """The GIF icons embedded in miniedit.py, as data: URIs, so the dashboard canvas uses the same artwork."""
    try:
        src = open(miniedit_path() or '', encoding='utf-8', errors='replace').read()
    except OSError:
        return {}
    out = {}
    for k, v in re.findall(r"'(\w+)'\s*:\s*PhotoImage\(\s*data=r?\"\"\"(.*?)\"\"\"", src, re.S):
        data = ''.join(v.split())
        try:
            base64.b64decode(data, validate=True)
        except ValueError:
            continue
        out[k] = 'data:image/gif;base64,' + data
    return out


def call(url, body=None, timeout=15):
    try:
        r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                   headers={'Content-Type': 'application/json'})
        return json.load(urllib.request.urlopen(r, timeout=timeout))
    except Exception as e:
        return {'offline': True, 'error': str(e)}


def running(n):
    return n in procs and procs[n].poll() is None


def start(n, cmd, env=None):
    if running(n):
        return {'ok': True, 'note': n + ' already running'}
    procs[n] = subprocess.Popen(cmd, cwd=ROOT, env=env or os.environ, start_new_session=True,
                                stdout=open(os.path.join(LOGS, n + '.log'), 'w'), stderr=subprocess.STDOUT)
    return {'ok': True}


def stop(n):
    if running(n):
        os.killpg(procs[n].pid, signal.SIGTERM)
        procs[n].wait(timeout=10)
    return {'ok': True}


# How to recognise our own processes, even ones started by an earlier dashboard session
SIGNATURES = {'mininet': ('run_topo.py',), 'controller': ('ryu.cmd.manager', 'metric_router.py')}


def leftovers(n):
    """PIDs of a controller / Mininet that this dashboard did not start (left over from an earlier session)."""
    try:
        ps = subprocess.run(['ps', '-eo', 'pid=,args='], capture_output=True, text=True).stdout
    except OSError:
        return []
    mine = procs[n].pid if running(n) else None
    out = []
    for line in ps.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and all(sig in parts[1] for sig in SIGNATURES[n]) and int(parts[0]) != mine \
                and int(parts[0]) != os.getpid():
            out.append(int(parts[0]))
    return out


def kill_leftovers(n):
    """Stop a leftover controller/Mininet (SIGTERM so Mininet shuts its network down, then SIGKILL)."""
    pids = leftovers(n)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(40):
        if not any(os.path.exists('/proc/%d' % pid) for pid in pids):
            break
        time.sleep(0.25)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    if pids and n == 'mininet':
        subprocess.run(['mn', '-c'], capture_output=True)
    return len(pids)


def mininet_owners():
    """Command lines of programs that currently own a live Mininet network (their hosts run as 'mininet:hN')."""
    try:
        ps = subprocess.run(['ps', '-eo', 'pid=,ppid=,args='], capture_output=True, text=True).stdout
    except OSError:
        return []
    rows = [l.split(None, 2) for l in ps.splitlines() if len(l.split(None, 2)) == 3]
    args = {pid: a for pid, _pp, a in rows}
    # A host whose parent is gone (ppid 1) is a leftover from a crashed run, not a live network
    owners = {args.get(pp, '') for _pid, pp, a in rows if 'mininet:' in a and pp != '1'}
    return sorted(o for o in owners if o and 'run_topo.py' not in o)


def leftover_interfaces():
    """Interfaces (s1-eth1 ...) or orphaned host shells left behind by a Mininet run that was not stopped cleanly."""
    try:
        out = subprocess.run(['ip', '-o', 'link', 'show'], capture_output=True, text=True).stdout
        ps = subprocess.run(['ps', '-eo', 'ppid=,args='], capture_output=True, text=True).stdout
    except OSError:
        return False
    orphans = any(l.split(None, 1)[0] == '1' and 'mininet:' in l for l in ps.splitlines() if l.strip())
    return orphans or bool(re.search(r'^\d+:\s+[a-z]+\d+-eth\d+[@:]', out, re.M))


def need_root():
    return None if os.geteuid() == 0 else {'error': 'Restart the dashboard with sudo: Mininet and MiniEdit need root.'}


def tail(n, k=25):
    try:
        return ''.join(open(os.path.join(LOGS, n + '.log'), errors='replace').readlines()[-k:])
    except OSError:
        return ''


def mn_to_topo(path):
    d = json.load(open(path))
    nodes, bad, ctl_of = {'switches': [], 'hosts': []}, [], {}
    kinds = {'legacyRouter': 'LegacyRouter', 'legacySwitch': 'LegacySwitch'}
    for key, kind in (('switches', 'switches'), ('routers', 'switches'), ('legacySwitches', 'switches'),
                      ('legacyRouters', 'switches'), ('hosts', 'hosts')):
        for i, n in enumerate(d.get(key, [])):
            o = n.get('opts', {})
            name = o.get('hostname') or ('h' if kind == 'hosts' else 's') + str(n.get('number', i + 1))
            if not re.fullmatch(r'%s\d+' % ('h' if kind == 'hosts' else 's'), name):
                bad.append(name)
            x, y = float(n.get('x', 0)), float(n.get('y', 0))
            k = 'Host' if kind == 'hosts' else kinds.get(o.get('switchType'), 'Switch')
            # x/y get normalised below; mx/my keep the exact MiniEdit canvas position for the dashboard drawing
            nodes[kind].append({'id': name, 'x': x, 'y': y, 'mx': x, 'my': y, 'kind': k})
            if o.get('controllers'):
                ctl_of[name] = list(o['controllers'])
    if bad:
        raise ValueError('Rename these nodes to s<N> / h<N> in MiniEdit (the controller maps names to DPIDs and MACs): '
                         + ', '.join(bad))
    allx = [n for k in nodes.values() for n in k]
    x0, x1 = min(n['x'] for n in allx), max(n['x'] for n in allx)
    y0, y1 = min(n['y'] for n in allx), max(n['y'] for n in allx)
    for n in allx:
        n['x'], n['y'] = (n['x'] - x0) / ((x1 - x0) or 1), (n['y'] - y0) / ((y1 - y0) or 1)
    num = lambda v, dflt: float(re.sub(r'[^0-9.]', '', str(v)) or dflt)
    links = []
    for l in d.get('links', []):
        o, e = l.get('opts', {}), {'a': l['src'], 'b': l['dest']}
        if e['a'][0] == 's' and e['b'][0] == 's':
            e.update(bw=num(o.get('bw'), 100), delay=num(o.get('delay'), 1))
        links.append(e)
    ctls = [{'id': c.get('opts', {}).get('hostname', 'c%d' % i), 'mx': float(c.get('x', 0)),
             'my': float(c.get('y', 0)), 'kind': 'Controller', 'opts': c.get('opts', {})}
            for i, c in enumerate(d.get('controllers') or [])
            if isinstance(c, dict)]
    names = {c['id'] for c in ctls}
    ctl_links = [{'a': s, 'b': c} for s, cs in ctl_of.items() for c in cs if c in names]
    name = re.sub(r'[^A-Za-z0-9_-]', '_', os.path.splitext(os.path.basename(path))[0])[:40] or 'imported'
    return {'name': name, 'switches': nodes['switches'], 'hosts': nodes['hosts'], 'links': links,
            'controllers': ctls, 'control_links': ctl_links, 'source': os.path.abspath(path)}


def topo_to_mn(t):
    """Dashboard topology -> MiniEdit .mn, laid out exactly as the dashboard draws it."""
    def pos(n):
        return (n['mx'], n['my']) if n.get('mx') is not None else (90 + n['x'] * 820, 70 + n['y'] * 440)

    def num(i):
        m = re.search(r'\d+', i)
        return int(m.group()) if m else 0

    def nice(v):
        v = float(v)
        return int(v) if v.is_integer() else v

    ctl_of = {}
    for l in t.get('control_links', []):
        ctl_of.setdefault(l['a'], []).append(l['b'])
    sw_type = {'LegacySwitch': 'legacySwitch', 'LegacyRouter': 'legacyRouter'}
    hosts, switches, ctls, links = [], [], [], []
    for h in t['hosts']:
        x, y = pos(h)
        hosts.append({'number': str(num(h['id'])), 'x': str(x), 'y': str(y),
                      'opts': {'hostname': h['id'], 'nodeNum': num(h['id']), 'sched': 'host'}})
    for s in t['switches']:
        x, y = pos(s)
        switches.append({'number': str(num(s['id'])), 'x': str(x), 'y': str(y),
                         'opts': {'hostname': s['id'], 'nodeNum': num(s['id']),
                                  'switchType': sw_type.get(s.get('kind'), 'default'),
                                  'controllers': ctl_of.get(s['id'], [])}})
    for c in t.get('controllers', []):
        x, y = pos(c)
        o = dict({'controllerType': 'remote', 'controllerProtocol': 'tcp', 'remoteIP': '127.0.0.1',
                  'remotePort': 6653}, **(c.get('opts') or {}))  # Ryu's OpenFlow port
        o['hostname'] = c['id']
        ctls.append({'x': str(x), 'y': str(y), 'opts': o})
    for l in t['links']:
        o = {}
        if 'bw' in l:
            o['bw'] = nice(l['bw'])
        if 'delay' in l:
            o['delay'] = '%gms' % float(l['delay'])
        links.append({'src': l['a'], 'dest': l['b'], 'opts': o})
    return {'version': '2', 'hosts': hosts, 'switches': switches, 'controllers': ctls, 'links': links}


def saved_path(name):
    return os.path.join(TOPOS, name + '.json')


FLAGS = ('unsaved', 'exists', 'saved_file', 'source_file', '_meta')


def same_net(a, b):
    """Same switches, hosts and links (positions and flags ignored)."""
    k = lambda t: (sorted(n['id'] for n in t.get('switches', [])), sorted(n['id'] for n in t.get('hosts', [])),
                   sorted((tuple(sorted((l['a'], l['b']))), l.get('bw'), l.get('delay')) for l in t.get('links', [])))
    return k(a) == k(b)


def remember(t, reason):
    """Keep a copy of a topology in state/history so it can be restored later."""
    if not t:
        return
    os.makedirs(HIST, exist_ok=True)
    files = history_files()
    if files:
        try:
            newest = json.load(open(files[0]))
            if newest.get('name') == t.get('name') and same_net(newest, t):
                return  # nothing new to keep
        except (OSError, ValueError):
            pass
    entry = {k: v for k, v in t.items() if k not in FLAGS}
    entry['_meta'] = {'when': time.time(), 'reason': reason, 'was_unsaved': bool(t.get('unsaved'))}
    json.dump(entry, open(os.path.join(HIST, '%d.json' % int(time.time() * 1000)), 'w'), indent=1)
    for old in history_files()[HIST_MAX:]:
        os.remove(old)


def history_files():
    return sorted(glob.glob(os.path.join(HIST, '*.json')), reverse=True)


def current():
    try:
        return json.load(open(LAST))
    except (OSError, ValueError):
        return None


def use(t, unsaved=False, reason=None):
    """Make t the current topology. A fresh import stays unsaved until the user picks Save or Don't save.
    With a reason, the topology being replaced is kept in the history first."""
    if reason:
        old = current()
        if old and not (old.get('name') == t.get('name') and same_net(old, t) and not old.get('unsaved')):
            remember(old, reason)
    t = {k: v for k, v in t.items() if k not in FLAGS}
    if unsaved:
        t['unsaved'] = True
    json.dump(t, open(LAST, 'w'), indent=1)
    return t


@app.get('/')
def index():
    return send_from_directory(HERE, 'index.html')


@app.get('/api/topology')
def topology():
    try:
        t = json.load(open(LAST))
    except OSError:
        return jsonify(None)
    sp = saved_path(t.get('name', ''))
    t['exists'] = os.path.exists(sp)
    if t['exists'] and not t.get('unsaved'):
        t['saved_file'] = where(sp)
    if t.get('source'):
        t['source_file'] = where(t['source'])
    return jsonify(t)


# How the built-in topologies are shown in the dashboard's list (the file names stay as they are).
BUILTIN = {'default': ('Example network', 'Built-in. Each metric picks a different route from h1 to h4.')}


@app.get('/api/topologies')
def topologies():
    """The topologies that can be loaded, built-in first, with a readable label and their size.
    'original' is the same network as 'default' (only the drawing differs), so it is not listed twice."""
    out, seen = [], []
    for p in sorted(glob.glob(os.path.join(TOPOS, '*.json'))):
        name = os.path.basename(p)[:-5]
        try:
            t = json.load(open(p))
        except (OSError, ValueError):
            continue
        builtin = name in PROTECTED
        if builtin and any(same_net(t, o) for o in seen):
            continue
        if builtin:
            seen.append(t)
        label, desc = BUILTIN.get(name, (name, 'Built-in.' if builtin else 'Saved by you.'))
        sw, hs = len(t.get('switches', [])), len(t.get('hosts', []))
        out.append({'name': name, 'label': label, 'desc': desc, 'builtin': builtin,
                    'size': '%d switch%s, %d host%s, %d links' % (sw, '' if sw == 1 else 'es', hs, '' if hs == 1 else 's',
                                                                  len(t.get('links', [])))})
    return jsonify(sorted(out, key=lambda x: (not x['builtin'], x['name'] != 'default', x['name'])))


@app.post('/api/topology/use')
def topology_use():
    name = (request.json or {}).get('name', '')
    if not SAFE.fullmatch(name) or not os.path.exists(saved_path(name)):
        return jsonify(error='No saved topology called ' + name), 404
    use(json.load(open(saved_path(name))), reason='before switching to ' + name)
    synced = sync_network()
    return jsonify(ok=True, note=('Loaded %s. ' % BUILTIN.get(name, (name,))[0]) + (synced + ' ' if synced else '') +
                   'Undo last change goes back.')


@app.get('/api/mininet_topos')
def mininet_topos_list():
    """Mininet's standard topologies (mn --topo ...), each with its parameters, for the dashboard's list."""
    try:
        import mininet.topolib  # noqa: F401  (only to say whether they can be built here)
        ok, why = True, ''
    except Exception as e:  # pylint: disable=broad-except
        ok, why = False, 'Mininet is not installed for this Python (%s), so these cannot be built.' % e
    return jsonify(available=ok, error=why, kinds=mininet_topos.kinds())


@app.post('/api/topology/mininet')
def topology_mininet():
    """Build one of Mininet's standard topologies with mininet.topo / mininet.topolib and load it.
    Body: {"topo": "tree", "params": {"depth": 2, "fanout": 3}, "bw": 100, "delay": 1}."""
    b = request.json or {}
    try:
        t = mininet_topos.build(str(b.get('topo', '')), b.get('params') or {}, b.get('bw', 100), b.get('delay', 1))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except ImportError as e:
        return jsonify(error='Mininet is not installed for this Python, so its topologies cannot be built: %s' % e), 500
    with SYNC_LOCK:
        use(t, reason='before loading ' + t['mininet']['mn'])
        synced = sync_network()
    renamed = any('mn_name' in n for n in t['switches'] + t['hosts'])
    sw, hs = len(t['switches']), len(t['hosts'])
    size = '%d switch%s, %d host%s' % (sw, '' if sw == 1 else 'es', hs, '' if hs == 1 else 's')
    return jsonify(ok=True, name=t['name'], note='Loaded %s: %s, switch links %g Mbps, %g ms. %s%s'
                   'Undo last change goes back.' % (
                       t['mininet']['mn'], size, t['mininet']['bw'], t['mininet']['delay'],
                       'Nodes were renamed s1.. and h1.. (the controller needs those names). ' if renamed else '',
                       synced + ' ' if synced else ''))


@app.post('/api/topology/save')
def topology_save():
    """Save the current (just imported) topology to the dashboard's list, optionally under a new name."""
    b = request.json or {}
    try:
        t = json.load(open(LAST))
    except OSError:
        return jsonify(error='No current topology to save.'), 404
    name = b.get('name') or t['name']
    if not SAFE.fullmatch(name):
        return jsonify(error='Use letters, digits, - and _ only (max 40) for the name.'), 400
    if name in PROTECTED:
        return jsonify(error='"%s" is a built-in topology and cannot be overwritten. Pick another name.' % name,
                       exists=True), 409
    if os.path.exists(saved_path(name)) and not b.get('overwrite'):
        return jsonify(error='A saved topology called %s already exists.' % name, exists=True), 409
    if os.path.exists(saved_path(name)):
        try:
            remember(json.load(open(saved_path(name))), 'saved copy of %s before it was replaced' % name)
        except (OSError, ValueError):
            pass
    t['name'] = name
    t = use(t)
    try:
        json.dump(t, open(saved_path(name), 'w'), indent=1)
    except OSError as e:
        return jsonify(error='Could not write %s: %s' % (saved_path(name), e)), 500
    w = where(saved_path(name))
    return jsonify(ok=True, file=w, note='Saved "%s" to %s' % (name, w['windows'] or w['path']))


@app.post('/api/topology/delete')
def topology_delete():
    name = (request.json or {}).get('name', '')
    if name in PROTECTED:
        return jsonify(error='"%s" is a built-in topology and cannot be deleted.' % name), 400
    if not SAFE.fullmatch(name) or not os.path.exists(saved_path(name)):
        return jsonify(error='No saved topology called ' + name), 404
    try:
        remember(json.load(open(saved_path(name))), 'saved copy of %s before it was deleted' % name)
    except (OSError, ValueError):
        pass
    os.remove(saved_path(name))
    return jsonify(ok=True, note='Deleted %s. Undo last change brings it back (then Save it again).' % name)


@app.get('/api/history')
def history():
    out = []
    for f in history_files():
        try:
            t = json.load(open(f))
        except (OSError, ValueError):
            continue
        m = t.get('_meta', {})
        out.append({'id': os.path.basename(f)[:-5], 'name': t.get('name', '?'), 'age': ago(m.get('when', 0)),
                    'when': m.get('when', 0), 'reason': m.get('reason', ''),
                    'counts': '%d sw, %d h, %d links' % (len(t.get('switches', [])), len(t.get('hosts', [])),
                                                         len(t.get('links', [])))})
    return jsonify(out)


@app.post('/api/history/restore')
def history_restore():
    hid = str((request.json or {}).get('id', ''))
    f = os.path.join(HIST, hid + '.json')
    if not re.fullmatch(r'\d+', hid) or not os.path.isfile(f):
        return jsonify(error='That history entry no longer exists.'), 404
    t = json.load(open(f))
    sp = saved_path(t.get('name', ''))
    # Offer Save again unless an identical saved copy already exists
    unsaved = not (os.path.exists(sp) and same_net(json.load(open(sp)), t))
    t = use(t, unsaved=unsaved, reason='before restoring ' + t.get('name', ''))
    os.remove(f)  # it is the current topology now; what it replaced went into History
    synced = sync_network()
    return jsonify(ok=True, note='Went back to %s. %sClicking Undo last change again switches back.'
                                 % (t['name'], synced + ' ' if synced else ''))


@app.post('/api/topology/discard')
def topology_discard():
    """Don't save: keep using the imported topology for this run, but leave the saved list untouched."""
    try:
        use(json.load(open(LAST)))
    except OSError:
        pass
    return jsonify(ok=True, note='Not saved to the dashboard. It stays loaded until you import or pick another one.')


@app.post('/api/topology/set')
def topology_set():
    """The topology drawn in the dashboard's own editor becomes the loaded one (unsaved until Save is chosen)."""
    t = (request.json or {}).get('topology') or {}
    sw = [str(n.get('id', '')) for n in t.get('switches', [])]
    hs = [str(n.get('id', '')) for n in t.get('hosts', [])]
    if not sw:
        return jsonify(error='Add at least one switch.'), 400
    bad = [i for i in sw if not re.fullmatch(r's[1-9]\d{0,2}', i)] + [i for i in hs if not re.fullmatch(r'h[1-9]\d{0,2}', i)]
    if bad or len(set(sw + hs)) != len(sw + hs):
        return jsonify(error='Node names must be unique and look like s1 or h1: ' + ', '.join(bad or ['duplicate name'])), 400
    known, seen, links = set(sw + hs), set(), []
    for l in t.get('links', []):
        a, b = str(l.get('a', '')), str(l.get('b', ''))
        if a not in known or b not in known or a == b or frozenset((a, b)) in seen or a[0] == b[0] == 'h':
            return jsonify(error='Link %s-%s is not valid (unknown node, duplicate, or host to host).' % (a, b)), 400
        seen.add(frozenset((a, b)))
        e = {'a': a, 'b': b}
        if a[0] == b[0] == 's':
            try:
                e['bw'], e['delay'] = float(l.get('bw') or 100), float(l.get('delay') if l.get('delay') is not None else 1)
            except (TypeError, ValueError):
                return jsonify(error='Bandwidth and delay of %s-%s must be numbers.' % (a, b)), 400
            if e['bw'] <= 0 or e['delay'] < 0:
                return jsonify(error='Link %s-%s needs a bandwidth above 0 and a delay of 0 or more.' % (a, b)), 400
        links.append(e)
    for h in hs:
        if sum(1 for l in links if h in (l['a'], l['b'])) != 1:
            return jsonify(error='Host %s must be connected to exactly one switch.' % h), 400
    clamp = lambda v: min(1.0, max(0.0, float(v or 0)))
    node = lambda n: {'id': str(n['id']), 'x': clamp(n.get('x')), 'y': clamp(n.get('y'))}
    name = str(t.get('name') or 'dashboard')
    name = name if SAFE.fullmatch(name) and name not in PROTECTED else 'dashboard'
    with SYNC_LOCK:
        use({'name': name, 'switches': [node(n) for n in t['switches']], 'hosts': [node(n) for n in t.get('hosts', [])],
             'links': links}, unsaved=True, reason='before applying a topology drawn in the dashboard')
        synced = sync_network()
    return jsonify(ok=True, note='Topology applied. ' + (synced + ' ' if synced else '') + 'Save it to keep it in the list.')


@app.get('/api/mn_files')
def list_mn_files():
    return jsonify(mn_files())


@app.get('/api/miniedit/icons')
def icons():
    return jsonify(miniedit_icons())


SYNC_LOCK = threading.RLock()  # one topology change at a time (button clicks and the MiniEdit watcher)
MN_WATCH = {'since': None, 'seen': {}, 'id': 0, 'note': '', 'when': 0}


def watch_miniedit():
    """While MiniEdit is open, a .mn file saved there (Ctrl+S) is imported automatically and the running network is
    brought in line with it: link bandwidth/delay changes and new switch links are applied live, other changes
    restart it. The result is shown in the dashboard, so nobody has to click Import."""
    while True:
        time.sleep(1.5)
        try:
            if not running('miniedit'):
                MN_WATCH['since'] = None
                continue
            files = {f['path']: f['mtime'] for f in mn_files()}
            if MN_WATCH['since'] is None:  # MiniEdit just opened: only saves from now on count
                MN_WATCH['since'], MN_WATCH['seen'] = time.time(), files
                continue
            saved = [p for p, m in files.items() if m > MN_WATCH['seen'].get(p, MN_WATCH['since'])]
            if not saved:
                continue
            p = max(saved, key=lambda q: files[q])
            time.sleep(0.5)  # let MiniEdit finish writing the file
            MN_WATCH['seen'] = {f['path']: f['mtime'] for f in mn_files()}
            with SYNC_LOCK:
                use(mn_to_topo(p), unsaved=True, reason='before importing ' + os.path.basename(p) + ' (saved in MiniEdit)')
                synced = sync_network()
            note = 'MiniEdit saved %s, so it was imported automatically. %s' % (os.path.basename(p), synced)
        except Exception as e:
            note = 'MiniEdit saved a file, but importing it failed: %s' % e
        MN_WATCH.update(id=MN_WATCH['id'] + 1, note=note.strip(), when=time.time())


@app.post('/api/import_mn')
def import_mn():
    p = (request.json or {}).get('path')
    if p and not os.path.isfile(p):
        return jsonify(error='File not found: ' + p), 404
    if not p:
        c = mn_files()
        if not c:
            return jsonify(error='No .mn file found yet. In MiniEdit click Save: it saves into this project\'s '
                                 'topologies folder (%s), then click Import again.' % (where(TOPOS)['windows'] or TOPOS)), 404
        p = c[0]['path']
    with SYNC_LOCK:
        try:
            t = use(mn_to_topo(p), unsaved=True, reason='before importing ' + os.path.basename(p))
        except Exception as e:
            return jsonify(error='Could not import %s: %s' % (os.path.basename(p), e)), 400
        synced = sync_network()
    w = where(p)
    return jsonify(ok=True, imported=p, file=w, name=t['name'], exists=os.path.exists(saved_path(t['name'])),
                   note='Imported %s (%s). %sSave it to keep it in the list.' % (w['windows'] or w['path'], ago(os.path.getmtime(p)),
                                                                                synced + ' ' if synced else ''))


@app.post('/api/miniedit/launch')
def miniedit():
    if need_root():
        return jsonify(need_root()), 400
    path = miniedit_path()
    if not path:
        return jsonify(error='miniedit.py not found. Put your edited copy in the project folder or set MINIEDIT.'), 404
    if running('miniedit'):
        return jsonify(ok=True, note='MiniEdit is already open. To load the current dashboard topology in it, '
                                     'close MiniEdit (save first if needed) and click Open MiniEdit again.')
    # Open the topology the dashboard is showing: its own .mn file when it has one (so Ctrl+S saves back to it),
    # otherwise a generated copy that MiniEdit treats as new and unsaved.
    args, note = [], 'MiniEdit opened with an empty canvas (no topology loaded).'
    try:
        t = json.load(open(LAST))
    except (OSError, ValueError):
        t = None
    if t:
        src = t.get('source')
        if src and src.endswith('.mn') and os.path.isfile(src):
            args = ['--open', src]
            note = ('MiniEdit opened %s for editing. Each time you save there (Ctrl+S) the dashboard imports it '
                    'and updates the running network by itself.' % os.path.basename(src))
        else:
            gen = os.path.join(STATE, 'miniedit_open.mn')
            json.dump(topo_to_mn(t), open(gen, 'w'), indent=1)
            args = ['--open', gen, '--unsaved-name', t['name']]
            note = ('MiniEdit opened "%s" for editing. Click Save there (it suggests %s.mn); the dashboard then '
                    'imports it and updates the running network by itself.' % (t['name'], t['name']))
    # MiniEdit's Save/Open dialogs start in topologies/, where Import looks first
    r = start('miniedit', [sys.executable, path] + args, dict(os.environ, MINIEDIT_SAVE_DIR=TOPOS))
    return jsonify(dict(r, note=note))


def topo_sig():
    """Fingerprint of the loaded topology's network (what the controller and Mininet were started with)."""
    t = current() or {}
    return json.dumps([sorted(n['id'] for n in t.get('switches', [])), sorted(n['id'] for n in t.get('hosts', [])),
                       sorted((min(l['a'], l['b']), max(l['a'], l['b']), fnum(l.get("bw")), fnum(l.get("delay")))
                              for l in t.get('links', []))])


def fnum(v):
    """10 and 10.0 are the same link setting."""
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


started_with = {}


def start_controller():
    if running('controller'):
        return {'ok': True, 'note': 'Controller is already running.'}
    old = kill_leftovers('controller')
    pre = 'Stopped a controller left running by an earlier dashboard session. ' if old else ''
    env = dict(os.environ, TOPO_FILE=LAST)
    code = 'from ryu.cmd.manager import main; main()'
    start('controller', [sys.executable, '-c', code, '--observe-links', '--wsapi-port', '8081',
                         'controller/metric_router.py'], env)
    started_with['controller'] = topo_sig()
    for _ in range(40):  # wait until its REST API answers (or it dies)
        time.sleep(0.25)
        if not running('controller'):
            last = [l for l in tail('controller', 8).splitlines() if l.strip()]
            return {'error': 'The controller stopped while starting: ' + (last[-1] if last else 'see Process logs'),
                    'status': 500}
        if not call(CTL + 'state').get('offline'):
            return {'ok': True, 'note': pre + 'Controller started. Next: start Mininet.'}
    return {'ok': True, 'note': 'Controller is starting (its API is not answering yet).'}


def start_mininet():
    if need_root():
        return dict(need_root(), status=400)
    if running('mininet'):
        return {'ok': True, 'note': 'Mininet is already running.'}
    t = current()
    if not t or not t.get('switches'):
        return {'error': 'No topology loaded. Pick one under Topology first.', 'status': 400}
    note = ''
    if kill_leftovers('mininet'):
        note = 'Stopped a Mininet network left running by an earlier dashboard session. '
    owners = mininet_owners()
    if owners:
        who = 'MiniEdit' if any('miniedit' in o.lower() for o in owners) else 'Another Mininet (%s)' % owners[0][:80]
        return {'error': '%s is already running a network, so the switch/host names clash. '
                         'Press Stop there first, then Start here again.' % who, 'status': 409}
    ovs_ok = lambda: subprocess.run(['ovs-vsctl', '--timeout=3', 'show'], capture_output=True).returncode == 0
    if not ovs_ok():
        subprocess.run(['service', 'openvswitch-switch', 'start'], capture_output=True)
        if not ovs_ok():
            return {'error': 'Open vSwitch is not running and could not be started. '
                             'In WSL run: sudo service openvswitch-switch start', 'status': 500}
        note += 'Started Open vSwitch. '
    if leftover_interfaces():
        subprocess.run(['mn', '-c'], capture_output=True)
        note += 'Cleaned up leftovers from an earlier run. '
    start('mininet', [sys.executable, 'run_topo.py', '--topo', LAST])
    started_with['mininet'] = topo_sig()
    for _ in range(120):  # wait for the network's command API, or report why it died
        time.sleep(0.25)
        if not running('mininet'):
            last = [l for l in tail('mininet', 8).splitlines() if l.strip()]
            return {'error': 'Mininet stopped while starting: ' + (last[-1] if last else 'see Process logs'),
                    'status': 500}
        if not call(NET, {'op': 'noop'}).get('offline'):
            break
    if not running('controller'):
        note += 'Note: the controller is not running, so hosts cannot reach each other yet. '
    return {'ok': True, 'note': note + 'Mininet started with %d switches and %d hosts.'
            % (len(t['switches']), len(t.get('hosts', [])))}


def stop_proc(what):
    stop(what)
    kill_leftovers(what)
    started_with.pop(what, None)
    if what == 'mininet':
        subprocess.run(['mn', '-c'], capture_output=True)
    return {'ok': True, 'note': ('Mininet' if what == 'mininet' else 'Controller') + ' stopped.'}


def reply(r):
    r = dict(r)
    status = r.pop('status', 200)
    return jsonify(r), status


@app.post('/api/<what>/<act>')
def control(what, act):
    if what not in ('controller', 'mininet') or act not in ('start', 'stop'):
        return jsonify(error='unknown'), 404
    if act == 'stop':
        return jsonify(stop_proc(what))
    return reply(start_controller() if what == 'controller' else start_mininet())


def sync_network():
    """Bring a running network in line with the loaded topology, so nobody has to press Restart.
    If only link bandwidth/delay changed, the new values are applied live (no restart, routes recomputed).
    If switches, hosts or links were added or removed, the running parts are restarted with the new topology,
    keeping the chosen metric. Returns a sentence for the user, or '' if nothing had to change."""
    live = [n for n in ('controller', 'mininet') if running(n)]
    sig = topo_sig()
    if not live or all(started_with.get(n) == sig for n in live):
        return ''
    old = started_with.get('mininet') or started_with.get('controller')
    new_l, old_l = json.loads(sig), json.loads(old) if old else None
    shape = lambda s: [s[0], s[1], sorted([l[0], l[1]] for l in s[2])]
    if old_l and len(live) == 2 and old_l[:2] == new_l[:2]:
        added = add_links_live(old_l, new_l, sig)
        if added:
            return added
    if old_l and len(live) == 2 and shape(old_l) == shape(new_l):
        before = {(l[0], l[1]): l for l in old_l[2]}
        changed = [l for l in new_l[2] if before.get((l[0], l[1])) != l and l[2] is not None]
        failed = []
        for a, b, bw, delay in changed:
            body = {'a': a, 'b': b, 'bw': bw, 'delay': delay}
            n, c = call(NET, {'op': 'link', **body}), call(CTL + 'link', body)
            if n.get('offline') or n.get('error') or c.get('offline') or c.get('error'):
                failed.append('%s-%s' % (a, b))
        if not failed:
            for n in live:
                started_with[n] = sig
            if not changed:
                return ''
            return 'Applied the new link settings to the running network (%s). Routes were recomputed.' % \
                   ', '.join('%s-%s' % (l[0], l[1]) for l in changed)
    st0 = call(CTL + 'state') if 'controller' in live else {}
    metric, algo = st0.get('metric'), st0.get('algorithm')
    for n in ('mininet', 'controller'):
        if n in live:
            stop_proc(n)
    for n in ('controller', 'mininet'):
        if n in live:
            r = start_controller() if n == 'controller' else start_mininet()
            if r.get('error'):
                return 'Tried to restart the network with the new topology, but: ' + r['error']
    if metric and metric != 'hop':
        call(CTL + 'metric', {'metric': metric})
    if algo and algo != 'dijkstra':
        call(CTL + 'algorithm', {'algorithm': algo})
    t = current() or {}
    if len(live) == 2:   # wait until the controller has found every link and host, so the next ping works first time
        want_l = sum(1 for l in t.get('links', []) if l['a'][0] == l['b'][0] == 's')
        for _ in range(80):
            st = call(CTL + 'state')
            if len(st.get('links', [])) >= want_l and len(st.get('hosts', [])) >= len(t.get('hosts', [])):
                break
            time.sleep(0.25)
    return ('The network was restarted with the new topology (%d switches, %d hosts) and is running again. '
            'The shortest paths are worked out again on the next ping.' % (len(t.get('switches', [])), len(t.get('hosts', []))))


def add_links_live(old_l, new_l, sig):
    """If the only structural change is new switch-to-switch links, add them to the running network instead of
    restarting it: Mininet creates each link with its capacity and delay and reports them to the controller, which
    discovers the link, costs it by those values and recomputes the routes. Returns a sentence, or '' to restart."""
    before = {(l[0], l[1]): l for l in old_l[2]}
    now = {(l[0], l[1]) for l in new_l[2]}
    added = [l for l in new_l[2] if (l[0], l[1]) not in before]
    if not added or not set(before) <= now or not all(l[0][0] == l[1][0] == 's' and l[2] is not None for l in added):
        return ''
    for a, b, bw, delay in added:
        r = call(NET, {'op': 'addlink', 'a': a, 'b': b, 'bw': bw, 'delay': 0 if delay is None else delay}, timeout=30)
        if r.get('offline') or r.get('error') or not r.get('ok'):
            return ''  # fall back to a restart
    for l in new_l[2]:  # existing links whose capacity or delay was edited in the same change
        old = before.get((l[0], l[1]))
        if old and old != l and l[2] is not None:
            body = {'a': l[0], 'b': l[1], 'bw': l[2], 'delay': l[3]}
            call(NET, {'op': 'link', **body}); call(CTL + 'link', body)
    want = {frozenset((l[0], l[1])) for l in added}
    for _ in range(60):  # the controller finds a new link by LLDP within a few seconds
        st = call(CTL + 'state')
        if want <= {frozenset((l['a'], l['b'])) for l in st.get('links', [])}:
            break
        time.sleep(0.25)
    for n in ('controller', 'mininet'):
        started_with[n] = sig
    return ('Added %s to the running network without a restart. The controller discovered the new link, '
            'used its capacity and delay, and recomputed the routes.' %
            ', '.join('%s-%s (%g Mbps, %g ms)' % (l[0], l[1], l[2], l[3] or 0) for l in added))


@app.post('/api/restart')
def restart_all():
    """Restart controller and Mininet so they use the topology that is loaded now."""
    if need_root():
        return jsonify(need_root()), 400
    stop_proc('mininet')
    stop_proc('controller')
    r = start_controller()
    if r.get('error'):
        return reply(r)
    r = start_mininet()
    if r.get('error'):
        return reply(r)
    return jsonify(ok=True, note='Restarted the controller and Mininet with the loaded topology. Ping to install routes.')


@app.get('/api/procs')
def procs_status():
    sig = topo_sig()
    out = {n: {'running': running(n), 'log': tail(n),
               'stale': running(n) and n in started_with and started_with[n] != sig}
           for n in ('controller', 'mininet', 'miniedit')}
    for n in ('controller', 'mininet'):
        out[n]['leftover'] = bool(leftovers(n))
    out['miniedit_sync'] = {'id': MN_WATCH['id'], 'note': MN_WATCH['note'], 'age': time.time() - MN_WATCH['when']}
    return jsonify(out)


@app.route('/api/ctl/<path:p>', methods=['GET', 'POST'])
def ctl(p):
    q = ('?' + request.query_string.decode()) if request.query_string else ''
    return jsonify(call(CTL + p + q, request.json if request.method == 'POST' else None))


@app.post('/api/net')
def net():
    b = request.json or {}
    if not running('mininet'):
        return jsonify(ok=False, error='Mininet is not running. Start it under Processes first.')
    if b.get('op') in ('ping', 'iperf3', 'trace', 'lbtest') and b.get('src') == b.get('dst'):
        return jsonify(ok=False, error='Pick two different hosts.')
    synced = sync_network()   # the topology was changed since the network started: catch up first
    if synced and not running('mininet'):
        return jsonify(ok=False, error=synced)
    if b.get('op') == 'lbtest':
        # every load test starts load balancing afresh: exact WRR shares, and in random mode a new random draw
        call(CTL + 'lb', {'reset': True})
    r = call(NET, b, timeout=180)
    if r.get('offline'):
        return jsonify(ok=False, error='Mininet is still starting (or stopped). Try again in a moment.')
    out = r.get('out', '')
    if b.get('op') == 'pingall' and 'total' in r:
        msg = 'Ping all: %d of %d host pairs reachable' % (r['reachable'], r['total'])
        r['note' if r.get('ok') else 'error'] = msg + ('.' if r.get('ok') else
                                                      '. Failed pairs are marked in the results. Is the controller running?')
    elif b.get('op') == 'trace' and 'hops' in r:
        msg = '%s -> %s: %s' % (b['src'], b['dst'], ' > '.join(r['path']))
        pm = re.search(r'pmtu (\d+)', out)   # tracepath sizes its probes to the path MTU
        r['pmtu'] = int(pm.group(1)) if pm else None
        sizes = ('. Sent: one 98-byte ping, then tracepath probes of up to %d-byte IP packets (%d bytes on the wire)'
                 % (r['pmtu'], r['pmtu'] + ETH_HDR)) if r['pmtu'] else ''
        if r.get('ok'):
            r['note'] = msg + ' (%d switch%s%s)' % (len(r['hops']), '' if len(r['hops']) == 1 else 'es',
                                                     ', %g ms round trip' % r['rtt'] if r.get('rtt') else '') + sizes
        else:
            bad = next((h['error'] for h in r['hops'] if 'error' in h), 'no switch on the way')
            r['error'] = msg + ': stopped, %s.' % bad
    elif b.get('op') == 'lbtest' and 'flows' in r:
        lb_report(b, r)
    elif 'command not found' in out:
        tool = b.get('op')
        r['error'] = '%s is not installed in WSL. Install it with: sudo apt install %s' % (tool, tool)
    elif b.get('op') == 'ping':
        m = re.search(r'(\d+) packets transmitted, (\d+) received', out)
        avg = re.search(r'= [\d.]+/([\d.]+)/', out)
        st = call(CTL + 'state')
        path, cost = None, None
        for x in st.get('paths', []):   # the controller stores each pair once, in either direction
            if (x['src'], x['dst']) in ((b['src'], b['dst']), (b['dst'], b['src'])):
                path, cost = (x['path'] if x['src'] == b['src'] else x['path'][::-1]), x.get('cost')
        if not path and r.get('ok'):
            # The packets got through but the controller has no route on record: read the route the
            # switches actually used from their flow tables, so the path can still be shown.
            tr = call(CTL + 'trace?src=%s&dst=%s' % (b['src'], b['dst'])).get('path') or []
            if len(tr) > 2 and tr[-1] == b['dst']:
                path = tr
        r.update(path=path, cost=cost, metric=st.get('metric'), sent=int(m.group(1)) if m else 0,
                 received=int(m.group(2)) if m else 0, rtt=float(avg.group(1)) if avg else None)
        # Packet size, from ping's own header line "PING 10.0.0.4 (10.0.0.4) 56(84) bytes of data."
        sz = re.search(r'(\d+)\((\d+)\) bytes of data', out)
        if sz:
            data, ip = int(sz.group(1)), int(sz.group(2))
            r['size'] = {'data': data, 'icmp': data + 8, 'ip': ip, 'frame': ip + ETH_HDR}
        got = '%s/%s replies' % (m.group(2), m.group(1)) if m else 'no replies'
        msg = '%s -> %s: %s%s%s' % (b['src'], b['dst'], got, (', avg %s ms' % avg.group(1)) if avg else '',
                                   (', path ' + ' > '.join(path)) if path else '')
        if r.get('size'):
            s = r['size']
            msg += ('. Each packet is %d bytes on the wire (%d data + 8 ICMP + 20 IP + 14 Ethernet): '
                    '%d request%s = %d bytes out, %d repl%s = %d bytes back'
                    % (s['frame'], s['data'], r['sent'], '' if r['sent'] == 1 else 's', r['sent'] * s['frame'],
                       r['received'], 'y' if r['received'] == 1 else 'ies', r['received'] * s['frame']))
        if synced:
            msg = synced + ' ' + msg
        if r.get('ok'):
            r['note'] = msg
        else:
            r['error'] = msg + ('. Is the controller running?' if not running('controller') else
                                '. The controller found no route; check that the link is up.')
    elif b.get('op') == 'iperf3' and r.get('ok'):
        # receiver summary line: "[  5]   0.00-3.04  sec  3.43 MBytes  9.47 Mbits/sec      receiver"
        m = re.findall(r'([\d.]+-[\d.]+)\s+sec\s+([\d.]+ [KMG]?Bytes)\s+([\d.]+ [KMG]?bits/sec).*receiver', out)
        if m:
            secs, amount, rate = m[-1]
            r['transfer'], r['rate'] = amount, rate
            r['note'] = ('%s -> %s: %s. %s of data arrived in %s s. On a real wire that is TCP packets of up to %d bytes '
                         '(1500-byte IP packets + 14 Ethernet). Full output in Test output.'
                         % (b['src'], b['dst'], rate, amount, secs.split('-')[1], 1500 + ETH_HDR))
        else:
            r['note'] = '%s -> %s: done (full output in Test output)' % (b['src'], b['dst'])
    return jsonify(r)


def mb(n):
    return '%.2f MB' % (n / 1e6) if n >= 1e5 else '%.1f KB' % (n / 1e3)


def lb_report(b, r):
    """Load test result: join each UDP flow Mininet sent (by its source port) with the path the controller's weighted
    round robin gave it and the byte counter of that flow's rule on the ingress switch, then sum per path."""
    src, dst = b['src'], b['dst']
    v = call(CTL + 'lb?src=%s&dst=%s&stats=1' % (src, dst))
    paths, fl = v.get('paths') or [], {f['sport']: f for f in v.get('flows') or [] if f['proto'] == 17}
    on = bool(v.get('enabled', call(CTL + 'lb').get('enabled')))   # the pair lookup fails if a host is unknown
    for f in r['flows']:
        a = fl.get(f['sport'])
        f['path'] = a['path'] if a else None
        f['rule_pkts'], f['rule_bytes'] = (a['pkts'], a['bytes']) if a else (None, None)
    for i, p in enumerate(paths):
        mine = [f for f in r['flows'] if f['path'] == i]
        p.update(test_flows=len(mine), test_sent=sum(f['sent'] for f in mine), test_recv=sum(f['recv'] for f in mine),
                 test_bytes=sum(f['rule_bytes'] or 0 for f in mine))
    n, frame = len(r['flows']), r['size']['frame']
    head = '%s -> %s: %d UDP flows of %d-byte packets (%s sent, %d of %d packets arrived)' % (
        src, dst, n, frame, mb(r['sent'] * frame), r['received'], r['sent'])
    used = [p for p in paths if p.get('test_flows')]
    tw = sum(p['weight'] for p in paths) or 1
    mode, label = v.get('mode', 'wrr'), v.get('mode_label') or 'weighted round robin'
    lines = ['', '*** Load management: %s (%s, metric %s, up to %s paths%s):'
             % (label, 'on' if on else 'OFF', v.get('metric', '?'), v.get('k', '?'),
                '' if mode == 'second' else ', from the third on within %gx the shortest cost' % (v.get('stretch') or 0))]
    if not on:
        r['note'] = head + '. Load balancing is off, so every flow took the shortest path. Turn it on and run the test again to spread them.'
        lines.append('    load balancing is off: every flow used the pair\'s shortest-path rules')
    elif len(paths) < 2 and not (mode == 'random' and (v.get('pool') or 0) > 1):
        r['note'] = head + '. The network has only one route between these hosts, so there was nothing to balance.'
        lines.append('    only one path qualifies for this pair: nothing to balance')
    else:
        unassigned = sum(1 for f in r['flows'] if f['path'] is None)
        if mode == 'random':
            used_n = sum(1 for p in paths if p['test_flows'])
            top = sorted(paths, key=lambda p: -p['test_flows'])[:3]
            r['note'] = head + ('. Random: the %d flows took %d different paths, drawn from all %s loop-free paths '
                                'between these hosts (each equally likely). Most used: %s.' % (
                n, used_n, v.get('pool') or '?', '; '.join('%s (%d flow%s)' % (' > '.join(p['path']), p['test_flows'],
                                                          '' if p['test_flows'] == 1 else 's') for p in top)))
        else:
            r['note'] = head + '. %s%s gave flows per path %s (expected %s%s). Bytes per path: %s.' % (
              label[0].upper() + label[1:], '' if mode == 'random' else ', weights ' + ':'.join(str(p['weight']) for p in paths),
              '/'.join(str(p['test_flows']) for p in paths), '/'.join('%g' % round(n * p['share'], 1) for p in paths),
              ' on average' if mode == 'random' else '',
              ', '.join('%d %s' % (i + 1, mb(p['test_bytes'])) for i, p in enumerate(paths))) + (
              ' %d flow%s had no load-balancing rule (still being set up or expired).' % (unassigned, '' if unassigned == 1 else 's')
              if unassigned else '')
        m2 = v.get('metric2_used') if mode == 'metric2' else None
        lines.append('  path    cost%s  weight  share   flows  expected   bytes on ingress rule   arrived/sent   route'
                     % ('  %14s' % (m2 + ' cost') if m2 else ''))
        for i, p in enumerate(paths):
            lines.append('  %4d  %6g%s  %6d  %4.0f%%  %6d  %8.1f   %21s   %6d/%-6d   %s' % (
                i + 1, p['cost'], '  %14g' % p.get('cost2', 0) if m2 else '', p['weight'], 100 * p['share'],
                p['test_flows'], n * p['share'], mb(p['test_bytes']), p['test_recv'], p['test_sent'],
                ' > '.join(p['path'])))
        lines += ['', ' flow  src port  path  rule pkts  rule bytes']
        for i, f in enumerate(r['flows'], 1):
            lines.append('%5d  %8d  %4s  %9s  %10s' % (i, f['sport'], '-' if f['path'] is None else f['path'] + 1,
                                                       '-' if f['rule_pkts'] is None else f['rule_pkts'],
                                                       '-' if f['rule_bytes'] is None else f['rule_bytes']))
    # spread over at least two paths; second shortest path mode instead puts every flow on path 2
    spread = used == paths[1:2] if mode == 'second' else len(used) >= min(2, n)
    r['ok'] = r['received'] > 0 and (not on or len(paths) < 2 or spread)
    if not r['ok'] and 'note' in r:
        r['error'] = r.pop('note')
    r.update(lb=dict(v, paths=paths), out=r['out'] + '\n'.join(lines))


@app.post('/api/links_up_all')
def links_up_all():
    """Bring every switch-to-switch link of the loaded topology back up, then report the recalculated routes."""
    if not running('mininet') or not running('controller'):
        return jsonify(ok=False, error='Start the controller and Mininet first; links can only be brought up on the running network.')
    t = current() or {}
    want = {tuple(sorted((l['a'], l['b']))) for l in t.get('links', []) if l['a'][0] == l['b'][0] == 's'}
    seen_now = lambda st: {tuple(sorted((l['a'], l['b']))) for l in st.get('links', [])}
    st = call(CTL + 'state')
    before = {(p['src'], p['dst']): p['path'] for p in st.get('paths', [])}
    down = sorted(want - seen_now(st))
    if not down:
        return jsonify(ok=True, note='All %d links are already up.' % len(want), links=[], changes=[])
    failed = [k for k in down if not call(NET, {'op': 'state', 'a': k[0], 'b': k[1], 'up': True}).get('ok')]
    for _ in range(60):   # wait until the controller has found them all again
        st = call(CTL + 'state')
        if not (set(down) - seen_now(st)):
            break
        time.sleep(0.25)
    time.sleep(0.3)
    st = call(CTL + 'state')
    missing = sorted(set(down) - seen_now(st))
    after = {(p['src'], p['dst']): p['path'] for p in st.get('paths', [])}
    changes = [{'src': k[0], 'dst': k[1], 'before': before.get(k), 'after': after.get(k)}
               for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]
    names = ', '.join('%s-%s' % k for k in down)
    note = 'Brought %d link%s back up: %s.' % (len(down), '' if len(down) == 1 else 's', names)
    if failed or missing:
        note += ' Not confirmed yet: %s.' % ', '.join('%s-%s' % k for k in sorted(set(failed) | set(missing)))
    note += (' Routes recalculated: %d changed.' % len(changes)) if changes else \
        (' Routes recalculated: the installed routes are still the shortest.' if after else ' Ping two hosts to install a route.')
    return jsonify(ok=not failed, note=note, links=[list(k) for k in down], changes=changes)


@app.post('/api/link')
def link():
    b = request.json or {}
    if not running('mininet') or not running('controller'):
        return jsonify(ok=False, error='Start the controller and Mininet first; link changes apply to the running network.')
    name = '%s-%s' % (b.get('a'), b.get('b'))
    pair = {b.get('a'), b.get('b')}
    installed = lambda st: {(p['src'], p['dst']): p['path'] for p in st.get('paths', [])}
    before = installed(call(CTL + 'state'))
    if 'up' in b:
        n = call(NET, {'op': 'state', **b})
        if n.get('offline') or not n.get('ok'):
            return jsonify(ok=False, error='Could not change %s: %s' % (name, n.get('error', 'Mininet is not running')))
        seen = False
        for _ in range(40):   # wait until the controller has noticed, so the routes below are the new ones
            st = call(CTL + 'state')
            seen = any({l['a'], l['b']} == pair for l in st.get('links', []))
            if seen == bool(b['up']):
                break
            time.sleep(0.25)
        time.sleep(0.3)
        head = ('Link %s is back up.' % name) if b['up'] else ('Link %s is down.' % name)
        if seen != bool(b['up']):
            head += ' The controller has not noticed yet, so the routes may change in a moment.'
    else:
        try:
            bw, delay = float(b['bw']), float(b['delay'])
        except (KeyError, TypeError, ValueError):
            return jsonify(ok=False, error='Capacity and delay must be numbers.')
        if bw <= 0 or delay < 0:
            return jsonify(ok=False, error='Capacity must be above 0 and delay 0 or more.')
        b.update(bw=bw, delay=delay)
        n, c = call(NET, {'op': 'link', **b}), call(CTL + 'link', b)
        problems = [w for w, r in (('Mininet', n), ('controller', c)) if r.get('offline') or r.get('error')]
        if problems:
            return jsonify(ok=False, error='Link %s not fully changed: %s did not accept it.' % (name, ' and '.join(problems)))
        # Keep the loaded topology in step with the network, so the map, the predictions, Save and Undo all use the new values.
        t = current()
        if t:
            for l in t.get('links', []):
                if {l['a'], l['b']} == pair:
                    l['bw'], l['delay'] = bw, delay
            use(t, unsaved=True, reason='before changing link %s' % name)
            for p in ('controller', 'mininet'):
                if running(p):
                    started_with[p] = topo_sig()
        time.sleep(0.3)
        head = 'Link %s is now %g Mbps, %g ms.' % (name, bw, delay)
    st = call(CTL + 'state')
    after, metric = installed(st), st.get('metric', 'hop')
    changes = [{'src': k[0], 'dst': k[1], 'before': before.get(k), 'after': after.get(k)}
               for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)]
    fmt = lambda p: ' > '.join(p[1:-1]) if p else 'no route'
    if changes:
        tail = 'Routes recalculated: %d changed (%s).%s' % (len(changes), '; '.join(
            '%s-%s now %s' % (c['src'], c['dst'], fmt(c['after'])) for c in changes),
            ' The new route is lit up on the map.' if any(c['after'] for c in changes) else '')
    elif not after:
        tail = 'No routes are installed yet. Ping two hosts and the controller picks the shortest path with the new values.'
    elif 'up' not in b and metric == 'hop':
        tail = ('Routes recalculated: none changed, because under Hop count every link costs 1. '
                'Pick Capacity or Delay to route by speed or delay.')
    else:
        tail = 'Routes recalculated: the %d installed route%s %s still the shortest.' % (
            len(after), '' if len(after) == 1 else 's', 'is' if len(after) == 1 else 'are')
    return jsonify(ok=True, note=head + ' ' + tail, changes=changes, link=sorted(pair), metric=metric,
                   up=b.get('up') if 'up' in b else None)


@app.post('/api/test')
def test():
    r = subprocess.run([sys.executable, 'tests/test_routing.py'], cwd=ROOT, capture_output=True, text=True, timeout=240)
    return jsonify(ok=r.returncode == 0, out=r.stdout + r.stderr)


def shutdown(*_):
    """Quitting the dashboard stops what it started, so nothing is left running in the background."""
    for n in ('mininet', 'controller'):
        if running(n):
            print('Stopping %s...' % n)
            try:
                stop_proc(n)
            except Exception as e:  # pylint: disable=broad-except
                print('  could not stop %s: %s' % (n, e))
    sys.exit(0)


if __name__ == '__main__':
    for d in (STATE, TOPOS, LOGS):
        os.makedirs(d, exist_ok=True)
    if not os.path.exists(LAST):  # fresh clone: start with the built-in topology
        shutil.copy(saved_path('default'), LAST)
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    for n, what in (('mininet', 'Mininet network'), ('controller', 'controller')):
        if leftovers(n):
            print('Note: a %s from an earlier session is still running; Start/Stop in the dashboard will clean it up.' % what)
    print('Dashboard on http://localhost:5000')
    threading.Thread(target=watch_miniedit, daemon=True).start()
    app.run(host='127.0.0.1', port=5000, threaded=True)
