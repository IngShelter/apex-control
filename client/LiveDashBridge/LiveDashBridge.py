"""LiveDashBridge -- opt-in extended telemetry for ac-live-telemetry.

Assetto Corsa in-game Python app (Python 3.3 runtime). It reads the AC shared
memory pages and streams a compact JSON datagram to the telemetry server at a
configurable rate so the dashboard can show pedals, tyre temperatures and fuel
for the focused driver.

Privacy: nothing is sent until the driver leaves streaming enabled. The button
in the app window toggles it at any time; the server simply hides the extra
gauges while the packets stop.

Install:
    copy this folder to
    ``...\\steamapps\\common\\assettocorsa\\apps\\python\\LiveDashBridge``

Python 3.3 constraints are deliberate: no f-strings, no typing, no pathlib, no
asyncio.
"""

import json
import os
import struct
import sys
import traceback

import ac

APP_NAME = "LiveDashBridge"
APP_DIR = os.path.dirname(os.path.realpath(__file__))
if APP_DIR not in sys.path:
    sys.path.append(APP_DIR)

# AC's embedded Python 3.3 ships no _ctypes extension. Bundle the matching
# 32/64-bit _ctypes.pyd under lib/ and put it first on sys.path before ctypes
# is imported by lib.sim_info.
_STDLIB_DIR = os.path.join(
    APP_DIR, "lib", "stdlib64" if struct.calcsize("P") == 8 else "stdlib"
)
if _STDLIB_DIR not in sys.path:
    sys.path.insert(0, _STDLIB_DIR)
os.environ["PATH"] = os.environ.get("PATH", "") + ";" + _STDLIB_DIR

import ctypes

try:
    from configparser import ConfigParser
except ImportError:  # pragma: no cover - Python 3.3 always has configparser
    from ConfigParser import ConfigParser

from lib import sim_info

DEFAULTS = {
    "server_host": "127.0.0.1",
    "server_port": "12001",
    "send_rate_hz": "20",
    "enabled_by_default": "true",
    "guid": "",
}

# Keys are module level on purpose: AC reloads the script on app restart and
# callbacks must not be closures over a dead object.
_bridge = None
_app_window = 0
_status_label = 0
_toggle_button = 0
_pending_toggle = False
_last_status = ""


def _log(message):
    try:
        ac.log("%s: %s" % (APP_NAME, message))
    except Exception:
        pass


def _config_path(name):
    return os.path.join(APP_DIR, name)


def load_config():
    """Read ``config.ini`` then overlay ``config.local.ini`` when present."""

    values = dict(DEFAULTS)
    parser = ConfigParser()
    parser.read(_config_path("config.ini"))

    local = ConfigParser()
    local.read(_config_path("config.local.ini"))

    for source in (parser, local):
        if source.has_section("bridge"):
            for key in DEFAULTS.keys():
                if source.has_option("bridge", key):
                    values[key] = source.get("bridge", key)

    return values


class _SockAddrIn(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_uint),
        ("sin_zero", ctypes.c_char * 8),
    ]


class UdpSender(object):
    """IPv4 UDP sender over ws2_32 via ctypes.

    AC's Python 3.3 has no ``_socket`` extension, so the standard ``socket``
    module cannot be imported. Winsock is already part of Windows; calling it
    through ctypes keeps the app self-contained.
    """

    AF_INET = 2
    SOCK_DGRAM = 2
    IPPROTO_UDP = 17
    FIONBIO = 0x8004667E

    def __init__(self, host, port):
        self.host = host
        self.port = int(port)
        self._ws2 = None
        self._sock = None
        self._addr = None
        self._started = False

    @property
    def is_open(self):
        return self._sock is not None

    def _address(self):
        parts = self.host.split(".")
        if len(parts) != 4:
            raise ValueError("server_host must be an IPv4 address: %s" % self.host)
        octets = [int(part) for part in parts]
        for value in octets:
            if value < 0 or value > 255:
                raise ValueError("invalid IPv4 address: %s" % self.host)
        packed = octets[0] | (octets[1] << 8) | (octets[2] << 16) | (octets[3] << 24)
        port_be = ((self.port & 0xFF) << 8) | ((self.port >> 8) & 0xFF)
        return _SockAddrIn(self.AF_INET, port_be, packed, b"")

    def open(self):
        if self._sock is not None:
            return True
        ws2 = ctypes.windll.ws2_32
        ws2.WSAStartup.argtypes = [ctypes.c_ushort, ctypes.c_void_p]
        ws2.WSAStartup.restype = ctypes.c_int
        ws2.socket.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        ws2.socket.restype = ctypes.c_void_p
        ws2.ioctlsocket.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_ulong)]
        ws2.ioctlsocket.restype = ctypes.c_int
        ws2.sendto.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        ws2.sendto.restype = ctypes.c_int
        ws2.closesocket.argtypes = [ctypes.c_void_p]
        ws2.closesocket.restype = ctypes.c_int
        ws2.WSAGetLastError.argtypes = []
        ws2.WSAGetLastError.restype = ctypes.c_int
        ws2.WSACleanup.argtypes = []
        ws2.WSACleanup.restype = ctypes.c_int

        data = ctypes.create_string_buffer(512)
        err = ws2.WSAStartup(0x0202, ctypes.cast(data, ctypes.c_void_p))
        if err != 0:
            raise OSError("WSAStartup failed: %d" % err)
        self._started = True

        sock = ws2.socket(self.AF_INET, self.SOCK_DGRAM, self.IPPROTO_UDP)
        invalid = ctypes.c_void_p(-1).value
        if not sock or sock == invalid:
            code = ws2.WSAGetLastError()
            self.close()
            raise OSError("socket failed: %d" % code)

        mode = ctypes.c_ulong(1)
        ws2.ioctlsocket(sock, self.FIONBIO, ctypes.byref(mode))
        self._ws2 = ws2
        self._sock = sock
        self._addr = self._address()
        return True

    def send(self, body):
        if self._sock is None:
            if not self.open():
                return False
        sent = self._ws2.sendto(
            self._sock,
            body,
            len(body),
            0,
            ctypes.cast(ctypes.byref(self._addr), ctypes.c_void_p),
            ctypes.sizeof(_SockAddrIn),
        )
        if sent < 0:
            raise OSError("sendto failed: %d" % self._ws2.WSAGetLastError())
        return True

    def close(self):
        ws2 = self._ws2
        sock = self._sock
        self._sock = None
        self._addr = None
        if ws2 is not None and sock is not None:
            try:
                ws2.closesocket(sock)
            except Exception:
                pass
        if self._started and ws2 is not None:
            try:
                ws2.WSACleanup()
            except Exception:
                pass
        self._started = False


class Bridge(object):
    """Owns the UDP socket and throttles transmission in ``acUpdate``."""

    def __init__(self, config):
        self.host = config["server_host"].strip()
        self.port = int(config["server_port"])
        self.rate_hz = max(1, min(60, int(config["send_rate_hz"])))
        self.guid = (config.get("guid") or "").strip()
        self.enabled = str(config["enabled_by_default"]).strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )

        self.sim = sim_info.SimInfo()
        self.socket = UdpSender(self.host, self.port)

        self._interval = 1.0 / float(self.rate_hz)
        self._accumulator = self._interval
        self._open_attempts = 0
        self.sent_packets = 0
        self.last_error = ""

    # ------------------------------------------------------------------ state

    def toggle(self):
        self.enabled = not self.enabled
        _log("streaming %s" % ("ENABLED" if self.enabled else "DISABLED"))
        return self.enabled

    def status_text(self):
        if not self.enabled:
            return "Streaming: OFF"
        if not self.sim.is_open:
            return "Streaming: ON (no shared memory)"
        return "Streaming: ON  %d pkts" % self.sent_packets

    def button_text(self):
        return "Disable streaming" if self.enabled else "Enable streaming"

    # ------------------------------------------------------------------- loop

    def update(self, delta_t):
        if not self.enabled:
            return
        try:
            delta = float(delta_t)
        except (TypeError, ValueError):
            return
        if delta <= 0.0:
            return

        self._accumulator += delta
        if self._accumulator < self._interval:
            return
        # Keep the phase so a slow frame never turns into a packet burst.
        while self._accumulator >= self._interval:
            self._accumulator -= self._interval

        if not self.sim.is_open:
            self._open_attempts += 1
            if self._open_attempts < 3 or self._open_attempts % 120 == 0:
                if not self.sim.open():
                    return

        snapshot = self.sim.snapshot()
        if snapshot is None:
            return
        self._send(snapshot)

    def _send(self, snapshot):
        payload = {
            "guid": self.guid,
            "driver": snapshot["driver"],
            "gas": snapshot["gas"],
            "brake": snapshot["brake"],
            "clutch": snapshot["clutch"],
            "steer": snapshot["steer"],
            "speed_kmh": snapshot["speed_kmh"],
            "gear": snapshot["gear"],
            "tyre_temp": snapshot["tyre_temp"],
            "tyre_surface": snapshot["tyre_surface"],
            "tyre_wear": snapshot["tyre_wear"],
            "brake_temp": snapshot["brake_temp"],
            "fuel": snapshot["fuel"],
            "max_fuel": snapshot["max_fuel"],
            "laps_completed": snapshot["laps_completed"],
            "lap_time_ms": snapshot["lap_time_ms"],
            "last_lap_ms": snapshot["last_lap_ms"],
            "best_lap_ms": snapshot["best_lap_ms"],
            "dist_m": snapshot["dist_m"],
            "norm_pos": snapshot["norm_pos"],
            "sector_index": snapshot["sector_index"],
            "last_sector_ms": snapshot["last_sector_ms"],
            "sectors": snapshot["sectors"],
            "last_lap_sectors": snapshot["last_lap_sectors"],
            "is_in_pit": snapshot["is_in_pit"],
        }
        try:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError) as exc:
            self.last_error = str(exc)
            return
        try:
            if self.socket.send(body):
                self.sent_packets += 1
        except Exception as exc:
            # A blocked or unreachable socket must never stall the render loop.
            self.last_error = str(exc)

    def close(self):
        try:
            self.socket.close()
        except Exception:
            pass
        self.sim.close()


# --------------------------------------------------------------- AC callbacks


def on_toggle_clicked(*args):
    """React to the in-game button without touching the UI in the callback.

    Adding or removing controls inside an AC callback crashes the game, so the
    click only raises a flag that ``acUpdate`` consumes.
    """

    global _pending_toggle
    _pending_toggle = True


def _refresh_ui():
    global _last_status
    if not _bridge or not _status_label:
        return
    text = _bridge.status_text()
    if text == _last_status:
        return
    _last_status = text
    try:
        ac.setText(_status_label, text)
        if _toggle_button:
            ac.setText(_toggle_button, _bridge.button_text())
    except Exception:
        pass


def acMain(ac_version):
    global _bridge, _app_window, _status_label, _toggle_button

    try:
        _bridge = Bridge(load_config())
    except Exception:
        _log("startup failed: %s" % traceback.format_exc())
        return APP_NAME

    _app_window = ac.newApp(APP_NAME)
    ac.setTitle(_app_window, APP_NAME)
    ac.setSize(_app_window, 220, 90)
    ac.drawBorder(_app_window, 0)

    _status_label = ac.addLabel(_app_window, _bridge.status_text())
    ac.setPosition(_status_label, 10, 10)

    _toggle_button = ac.addButton(_app_window, _bridge.button_text())
    ac.setPosition(_toggle_button, 10, 44)
    ac.setSize(_toggle_button, 200, 34)
    ac.addOnClickedListener(_toggle_button, on_toggle_clicked)

    _log("loaded, target %s:%d at %d Hz" % (_bridge.host, _bridge.port, _bridge.rate_hz))
    return APP_NAME


def acUpdate(delta_t):
    global _pending_toggle

    if _bridge is None:
        return

    if _pending_toggle:
        _pending_toggle = False
        _bridge.toggle()
        _refresh_ui()

    try:
        _bridge.update(delta_t)
    except Exception:
        _log("update failed: %s" % traceback.format_exc())

    _refresh_ui()


def acShutdown():
    if _bridge is not None:
        _bridge.close()
