# SDN Metric Router

A software-defined networking (SDN) controller that routes traffic along the **shortest path under a selectable cost metric**: fewest hops, highest capacity, or lowest delay. It runs on an emulated network in Mininet with Open vSwitch (OpenFlow 1.3). A web dashboard lets you design topologies, run the network, switch metrics, change links live and watch the routes change.

- **Controller** (Ryu): discovers switches, links and hosts, computes paths with Dijkstra, installs per-pair flow rules, and reroutes when a link or the metric changes. It also measures convergence time.
- **Dashboard** (Flask): shows the network drawn like MiniEdit, starts and stops everything, and runs pings, iperf3 and the test suite.
- **MiniEdit** (included, restyled): draw topologies and save them as `.mn` files, which the dashboard imports.

## How routing works

The controller builds a graph of the switches it discovers, gives every switch-to-switch link a cost, and runs Dijkstra for each host pair:

| Metric | Link cost | Picks |
|---|---|---|
| `hop` | 1 | the path with the fewest switches |
| `capacity` | 1000 / bandwidth (Mbps) | high-bandwidth links |
| `delay` | link delay (ms) | the lowest total delay |

When the metric changes, or a link's bandwidth or delay changes or the link goes down, the controller recomputes every path and replaces the flow rules. It times the change from request to the last OpenFlow barrier reply and logs it as the convergence time.

In the built-in topology the three metrics pick three different routes from h1 to h4:

| Metric | Path h1 → h4 |
|---|---|
| hop | h1 > s1 > s2 > s6 > h4 |
| delay | h1 > s1 > s3 > s4 > s6 > h4 |
| capacity | h1 > s1 > s5 > s6 > h4 |

## Requirements

Mininet emulates a network with real Linux kernel features, so it needs Linux: either Ubuntu installed directly, or Ubuntu inside WSL2 on Windows. Everything runs as root (`sudo`).

### Operating system

| | Requirement | Notes |
|---|---|---|
| Linux | **Ubuntu 20.04** | Its default Python is 3.8, which Ryu needs. Newer Ubuntu releases ship Python 3.10+, which Ryu 4.34 doesn't install on. |
| Windows only | **WSL2** (not WSL1) | WSL1 has no real Linux kernel, so Open vSwitch and network namespaces don't work. Install with `wsl --install -d Ubuntu-20.04`, or convert an existing distro with `wsl --set-version <distro> 2`. |
| Windows only | **WSLg** | Needed only for MiniEdit's window. Included with Windows 11 and current WSL releases (`wsl --update`). The dashboard works without it. |
| Windows only | WSL localhost forwarding | On by default; it lets the Windows browser open `http://localhost:5000` running inside WSL. |

### Linux kernel features

Mininet and Open vSwitch rely on these kernel features. Standard Ubuntu kernels and the Microsoft WSL2 kernel include them; `scripts/setup.sh` checks for them.

| Feature | Used for |
|---|---|
| `openvswitch` module | the virtual OpenFlow switches |
| network namespaces | giving each host its own network stack |
| veth pairs | the virtual cables between hosts and switches |
| `sch_htb` and `sch_netem` (traffic control) | link bandwidth limits and link delay |

### Networking

- **IPv4 only.** Host *N* gets `10.0.0.N/24` and MAC `00:00:00:00:00:N`, so a topology can have up to 254 hosts. The controller answers ARP itself (proxy ARP), so ARP is never flooded. IPv6 traffic is ignored.
- **No IP forwarding or routing setup is needed** on your machine. All hosts share one subnet, and the OpenFlow rules move the packets.
- **These local ports must be free:**

| Port | Used by |
|---|---|
| 5000 | the dashboard |
| 8081 | the controller's REST API |
| 6653 | OpenFlow (switches connect to the controller here) |
| 8090 | the Mininet command API (ping, iperf3, link changes) |

### Software

| Package | Version tested | Installed by |
|---|---|---|
| Python | 3.8.10 | Ubuntu 20.04 |
| Mininet | 2.3.0, built from source | `scripts/setup.sh` (Ubuntu's apt package is the older 2.2.2) |
| Open vSwitch | 2.13.8 | apt: `openvswitch-switch` |
| iproute2, iputils-ping, procps | Ubuntu 20.04 versions | apt (`ip`, `tc`, `ping`, `ps`, `pgrep`) |
| iperf3 | 3.7 | apt: `iperf3` |
| Tk, xterm | Tk 8.6 | apt: `python3-tk`, `xterm` (MiniEdit's window and host terminals) |
| Ryu, eventlet, dnspython, Flask and their dependencies | pinned in [requirements.txt](requirements.txt) | pip |

Tested on Windows build 26300 with WSL 3.0.5, kernel 6.18.58.1-microsoft-standard-WSL2, and Ubuntu 20.04.3.

## Installation

```bash
git clone https://github.com/FarazPaikar/Metric-aware-shortest-path-routing-controller.git sdn-metric-router
cd sdn-metric-router
sudo bash scripts/setup.sh
```

The setup script:
- checks that it isn't running on WSL1;
- installs the apt packages;
- builds Mininet 2.3.0 if Mininet isn't installed yet;
- installs the pip packages;
- starts Open vSwitch;
- checks the kernel features.

To install by hand:

```bash
sudo apt install openvswitch-switch iproute2 iputils-ping iperf3 procps python3-pip python3-tk xterm
git clone --branch 2.3.0 https://github.com/mininet/mininet.git && sudo PYTHON=python3 mininet/util/install.sh -n
sudo python3 -m pip install -r requirements.txt
```

If `pip install` fails while installing Ryu, install an older setuptools first: `sudo python3 -m pip install "setuptools<58"`.

## Quick start

```bash
sudo python3 dashboard/app.py
```

Open <http://localhost:5000>, then:

1. **Processes:** click **Start** on the Controller, then **Start** on Mininet.
2. **Traffic:** pick two hosts (for example h1 and h4) and click **Ping**. The route is drawn in blue on the map.
3. **Cost metric:** switch between hop, capacity and delay and watch the route change.
4. Click a switch-to-switch link on the map to change its bandwidth or delay, or take it down.
5. Click **Run test suite** for the automated checks.

Press Ctrl+C in the terminal to quit. The dashboard stops the controller and Mininet before it exits.

## Using the dashboard

### Topology panel

| Control | What it does |
|---|---|
| **Open MiniEdit** | Opens the loaded topology in MiniEdit for editing. If it came from a `.mn` file, that file is opened and Ctrl+S saves back to it. Otherwise MiniEdit opens a new, unsaved copy. |
| **Import latest .mn** | Loads the newest MiniEdit file. The list underneath lets you import any `.mn` file it finds. |
| **Save to dashboard / Don't save** | Shown after an import. Saving adds it to the saved list as `topologies/<name>.json`. Don't save keeps it loaded for this session only. |
| **Saved in the dashboard: Use / Delete** | Switches to a saved topology, or deletes one. |
| **History: Back / Restore** | Every topology the dashboard replaces is kept (last 40) and can be restored. |

`default` and `original` are built in (6 switches, 4 hosts, 12 links) and can't be deleted or overwritten from the dashboard. `topologies/original.mn` is the same network as a MiniEdit file.

### Running the network

| Panel | Controls |
|---|---|
| **Processes** | Start or stop the Ryu controller and the Mininet network. Start the controller first. If you load a different topology while they run, **Restart both** applies it. |
| **Cost metric** | `hop`, `capacity`, `delay`. Switching recomputes every route straight away. |
| **Traffic** | **Ping** (replies, average time and the path taken), **iperf3** (throughput; the full output is in the Test output tab), **Run test suite**. |
| **Link** (click a link on the map) | **Apply** a new bandwidth or delay, **Take down**, **Bring up**. The controller reroutes and logs the convergence time. |

Each panel shows its result under its buttons. A greyed-out button shows why it can't be used yet (for example "Start the controller and Mininet first"). The tabs under the map show the computed paths, the flow tables on each switch, the convergence log, test output and process logs.

### Topology rules

The controller works out switch IDs and host addresses from node names, so in MiniEdit:

- Switches must be named `s1`, `s2`, …. Switch *N* gets datapath ID *N*.
- Hosts must be named `h1`, `h2`, …. Host *N* gets IP `10.0.0.N` and MAC `00:00:00:00:00:N`.
- Set bandwidth (Mbps) and delay (ms) on switch-to-switch links (right-click a link → Link Options).

MiniEdit warns you before saving if a name doesn't follow this.

## Running without the dashboard

```bash
# 1. Controller (REST API on port 8081, OpenFlow on 6653)
TOPO_FILE=topologies/default.json ryu-manager --observe-links --wsapi-port 8081 controller/metric_router.py

# 2. Network, in a second terminal (command API on port 8090)
sudo python3 run_topo.py --topo topologies/default.json

# 3. Tests, in a third terminal
python3 tests/test_routing.py
```

## Tests and evidence

`tests/test_routing.py` needs the controller and Mininet running. It checks:

- discovery: switches, links and hosts match the topology;
- for each metric: the computed path is cost-optimal (checked against an independent Bellman-Ford), the switches' flow tables trace exactly that path, pings succeed through the installed rules, and convergence is under 2000 ms (change with `--deadline-ms`);
- changing the metric changes the path, and a live link change triggers a reroute.

Results are written to:

- `logs/test_results.csv`: the path, cost and convergence time measured for each metric;
- `logs/events.csv`: every routing event with its timestamp, metric, convergence time (ms) and total path cost.

## Project structure

```
sdn-metric-router/
├── controller/
│   └── metric_router.py     Ryu app: discovery, Dijkstra, flow rules, rerouting, REST API
├── dashboard/
│   ├── app.py               Flask server: process control, topology import/save/history
│   └── index.html           Web UI (single page)
├── tools/
│   └── minieditBetter.py    MiniEdit topology editor (restyled, saves to topologies/)
├── tests/
│   └── test_routing.py      Automated checks
├── topologies/              Saved topologies (.json for the dashboard, .mn for MiniEdit)
├── scripts/
│   └── setup.sh             One-time install for Ubuntu / WSL
├── run_topo.py              Builds the Mininet network from a topology file
├── logs/                    Runtime logs and CSV evidence (not committed)
├── state/                   Loaded topology and history (not committed)
└── requirements.txt
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `RTNETLINK answers: File exists` | Interfaces were left behind by an earlier run. The dashboard and MiniEdit clean this up for you; by hand, run `sudo mn -c`. |
| "Another Mininet … is already running" | A network started outside the dashboard (for example MiniEdit's Run) is using the same names. Stop it there first. |
| "Open vSwitch is not running" | WSL doesn't start services at boot. The dashboard starts it for you; by hand, run `sudo service openvswitch-switch start`. |
| Ping fails | Start the controller *before* (or together with) Mininet, and check that the hosts are connected. The Process logs tab shows controller and Mininet errors. |
| "iperf3 is not installed" | `sudo apt install iperf3` |
| "Restart the dashboard with sudo" | Mininet and MiniEdit need root: `sudo python3 dashboard/app.py`. |
| `pip install ryu` fails | Use Python 3.8 or 3.9 (Ubuntu 20.04's default `python3`). If it still fails, run `sudo python3 -m pip install "setuptools<58"` and retry. |
| Port already in use (5000, 8081, 6653 or 8090) | Another copy of the dashboard, controller or network is running. Stop it, or run `sudo ss -ltnp` to see what holds the port. |
| Links have no delay or bandwidth limit | The kernel is missing `sch_netem`/`sch_htb`. On WSL run `wsl --update`; on Linux run `sudo modprobe sch_netem sch_htb`. |

## Credits

`tools/minieditBetter.py` is a modified version of MiniEdit by Bob Lantz and Gregory Gee, part of the [Mininet](https://github.com/mininet/mininet) project and distributed under the Mininet license.
