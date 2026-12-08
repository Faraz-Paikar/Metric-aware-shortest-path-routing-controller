# SDN Metric Router

## Install

Needs Ubuntu 20.04 (on Windows, use WSL2).

**Windows only:** in PowerShell as administrator, run the commands below, restart if asked, then open **Ubuntu 20.04** from the Start menu and create a user.

```powershell
wsl --install -d Ubuntu-20.04
wsl --update
```

**In Ubuntu:**

```bash
cd ~
git clone https://github.com/Faraz-Paikar/Metric-aware-shortest-path-routing-controller.git
cd Metric-aware-shortest-path-routing-controller
sudo bash scripts/setup.sh
```

## Run the demo

```bash
cd ~/Metric-aware-shortest-path-routing-controller
sudo python3 dashboard/app.py
```

1. Open <http://localhost:5000> in your browser.
2. Click **Start** on the Controller, then **Start** on Mininet.
3. Pick two hosts (for example h1 and h4) and click **Ping**. The route lights up on the map.
4. Switch the **Routing metric** (Hop count, Capacity, Delay) and ping again to see the route change.

Press Ctrl+C in the terminal to stop.
