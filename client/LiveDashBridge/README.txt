LiveDashBridge — Assetto Corsa in-game telemetry bridge
======================================================

Sends your car's shared-memory telemetry (tyres, brakes, fuel, pedals, sectors,
distance trace) to the Apex Control pitwall server over UDP.

The server side feeds every car through AssettoServer; this app adds the
extended data for YOUR human car so the dashboard can show tyre temperatures,
brake temperatures, fuel, pedals and speed/throttle comparison traces.

Install with Content Manager
----------------------------
1. Drag LiveDashBridge.zip onto Content Manager (or use Mods > Install mods).
2. Content Manager extracts it to:
      ...\steamapps\common\assettocorsa\apps\python\LiveDashBridge\
3. Start Assetto Corsa. If the app is not active, enable
   "LiveDashBridge" in the Python Apps list (in-game Apps / Python Apps).
   You can also check Documents\Assetto Corsa\cfg\python.ini:
      [LIVEDASHBRIDGE]
      ACTIVE=1
4. Join the server. A small LiveDashBridge window appears with
   "Streaming: ON ... pkts" and a Disable streaming button.

Manual install
--------------
Copy the "apps" folder from the archive into your Assetto Corsa install folder
so you end up with:
   apps\python\LiveDashBridge\LiveDashBridge.py
   apps\python\LiveDashBridge\config.ini
   apps\python\LiveDashBridge\lib\...

Configuration
-------------
Edit apps\python\LiveDashBridge\config.ini:

   [bridge]
   server_host = YOUR_SERVER_IP
   server_port = 12001
   send_rate_hz = 20
   enabled_by_default = true
   guid =

- server_host / server_port: the telemetry collector (UDP 12001 by default).
  Use the LAN IP or VPN/Tailscale IPv4 address of the machine running the
  pitwall backend. Put machine-specific values in config.local.ini, which
  overrides config.ini.
  The value must be an IPv4 literal — hostnames are not supported.
- send_rate_hz: packets per second (default 20, max 60).
- enabled_by_default: true starts streaming when the app loads; false means
  you press "Enable streaming" in the app window.
- guid: optional; only needed if two drivers share the same name.

Dashboard
---------
Open the pitwall in a browser:
   http://YOUR_SERVER_IP:8000/

Your car gets a green "BRIDGE LIVE" badge in the inspector and becomes
available for Speed/Throttle traces in Driver Comparison.
