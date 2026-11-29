#!/usr/bin/env python3
"""Dashboard: run with `sudo python3 dashboard/app.py` (Mininet and MiniEdit need root)."""
import base64, glob, json, os, re, shutil, signal, subprocess, sys, time, urllib.request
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


def call(url, body=None):
    try:
        r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                   headers={'Content-Type': 'application/json'})
        return json.load(urllib.request.urlopen(r, timeout=15))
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


@app.get('/api/topologies')
def topologies():
    return jsonify(sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(TOPOS, '*.json'))))


@app.post('/api/topology/use')
def topology_use():
    name = (request.json or {}).get('name', '')
    if not SAFE.fullmatch(name) or not os.path.exists(saved_path(name)):
        return jsonify(error='No saved topology called ' + name), 404
    use(json.load(open(saved_path(name))), reason='before switching to ' + name)
    return jsonify(ok=True, note='Loaded saved topology %s. The previous one is in History.' % name)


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
    return jsonify(ok=True, note='Deleted saved topology %s. A copy is kept in History if you need it back.' % name)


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
    return jsonify(ok=True, note='Restored %s. What was loaded before is now in History, so you can go back again.'
                                 % t['name'])


@app.post('/api/topology/discard')
def topology_discard():
    """Don't save: keep using the imported topology for this run, but leave the saved list untouched."""
    try:
        use(json.load(open(LAST)))
    except OSError:
        pass
    return jsonify(ok=True, note='Not saved to the dashboard. It stays loaded until you import or pick another one.')


@app.get('/api/mn_files')
def list_mn_files():
    return jsonify(mn_files())


@app.get('/api/miniedit/icons')
def icons():
    return jsonify(miniedit_icons())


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
    try:
        t = use(mn_to_topo(p), unsaved=True, reason='before importing ' + os.path.basename(p))
    except Exception as e:
        return jsonify(error='Could not import %s: %s' % (os.path.basename(p), e)), 400
    w = where(p)
    return jsonify(ok=True, imported=p, file=w, name=t['name'], exists=os.path.exists(saved_path(t['name'])),
                   note='Imported %s (%s). Choose Save or Don\'t save above the canvas.' % (w['windows'] or w['path'], ago(os.path.getmtime(p))))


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
            note = 'MiniEdit opened %s for editing. Save there, then Import here.' % os.path.basename(src)
        else:
            gen = os.path.join(STATE, 'miniedit_open.mn')
            json.dump(topo_to_mn(t), open(gen, 'w'), indent=1)
            args = ['--open', gen, '--unsaved-name', t['name']]
            note = ('MiniEdit opened "%s" for editing. Click Save there (it suggests %s.mn), then Import here.'
                    % (t['name'], t['name']))
    # MiniEdit's Save/Open dialogs start in topologies/, where Import looks first
    r = start('miniedit', [sys.executable, path] + args, dict(os.environ, MINIEDIT_SAVE_DIR=TOPOS))
    return jsonify(dict(r, note=note))


def topo_sig():
    """Fingerprint of the loaded topology's network (what the controller and Mininet were started with)."""
    t = current() or {}
    return json.dumps([sorted(n['id'] for n in t.get('switches', [])), sorted(n['id'] for n in t.get('hosts', [])),
                       sorted((min(l['a'], l['b']), max(l['a'], l['b']), l.get('bw'), l.get('delay'))
                              for l in t.get('links', []))])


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
    if b.get('op') in ('ping', 'iperf3') and b.get('src') == b.get('dst'):
        return jsonify(ok=False, error='Pick two different hosts.')
    r = call(NET, b)
    if r.get('offline'):
        return jsonify(ok=False, error='Mininet is still starting (or stopped). Try again in a moment.')
    out = r.get('out', '')
    if 'command not found' in out:
        tool = b.get('op')
        r['error'] = '%s is not installed in WSL. Install it with: sudo apt install %s' % (tool, tool)
    elif b.get('op') == 'ping':
        m = re.search(r'(\d+) packets transmitted, (\d+) received', out)
        avg = re.search(r'= [\d.]+/([\d.]+)/', out)
        st = call(CTL + 'state')
        path = next((x['path'] for x in st.get('paths', []) if x['src'] == b['src'] and x['dst'] == b['dst']), None)
        got = '%s/%s replies' % (m.group(2), m.group(1)) if m else 'no replies'
        msg = '%s -> %s: %s%s%s' % (b['src'], b['dst'], got, (', avg %s ms' % avg.group(1)) if avg else '',
                                   (', path ' + ' > '.join(path)) if path else '')
        if r.get('ok'):
            r['note'] = msg
        else:
            r['error'] = msg + ('. Is the controller running?' if not running('controller') else
                                '. The controller found no route; check that the link is up.')
    elif b.get('op') == 'iperf3' and r.get('ok'):
        m = re.findall(r'([\d.]+ [KMG]bits/sec).*receiver', out)
        r['note'] = '%s -> %s: %s' % (b['src'], b['dst'], m[-1] if m else 'done') + ' (full output in Test output)'
    return jsonify(r)


@app.post('/api/link')
def link():
    b = request.json or {}
    if not running('mininet') or not running('controller'):
        return jsonify(ok=False, error='Start the controller and Mininet first; link changes apply to the running network.')
    name = '%s-%s' % (b.get('a'), b.get('b'))
    if 'up' in b:
        n = call(NET, {'op': 'state', **b})
        if n.get('offline') or not n.get('ok'):
            return jsonify(ok=False, error='Could not change %s: %s' % (name, n.get('error', 'Mininet is not running')))
        return jsonify(ok=True, note='Link %s is %s. The controller reroutes around it.' % (name, 'up' if b['up'] else 'down'))
    n, c = call(NET, {'op': 'link', **b}), call(CTL + 'link', b)
    problems = [w for w, r in (('Mininet', n), ('controller', c)) if r.get('offline') or r.get('error')]
    if problems:
        return jsonify(ok=False, error='Link %s not fully changed: %s did not accept it.' % (name, ' and '.join(problems)))
    return jsonify(ok=True, note='Link %s set to %g Mbps, %g ms. Paths recomputed.' % (name, float(b['bw']), float(b['delay'])))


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
    app.run(host='127.0.0.1', port=5000, threaded=True)
