"""Shared-memory reader for Assetto Corsa (Python 3.3 compatible).

Assetto Corsa 1.14.3 publishes three memory-mapped files that the pitwall
bridge reads:

* ``Local\\acpmf_physics``  -- pedals, fuel, tyre temps/wear, brake temps
* ``Local\\acpmf_graphics`` -- session state, timings, position, sectors
* ``Local\\acpmf_static``   -- driver nick, car and track names, max fuel

Field order follows the AC 1.14.3 ``SPageFile*`` layout used by the local
telemetry logger in ``src/layout.ts`` (packed to 4 bytes). Every field the
bridge sends is read from this struct, so verifying the offsets against that
file keeps the bridge and the logger in agreement.

This module maps them read-only with ``ctypes`` and exposes a narrow, safe
surface: nothing here may raise into the game's update loop.
"""

import ctypes

FILE_MAP_READ = 0x0004

PHYSICS_MAP = "Local\\acpmf_physics"
GRAPHICS_MAP = "Local\\acpmf_graphics"
STATIC_MAP = "Local\\acpmf_static"

_AC_STATUS_OFF = 0


class SPageFilePhysics(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("packetId", ctypes.c_int),
        ("gas", ctypes.c_float),
        ("brake", ctypes.c_float),
        ("fuel", ctypes.c_float),
        ("gear", ctypes.c_int),
        ("rpms", ctypes.c_int),
        ("steerAngle", ctypes.c_float),
        ("speedKmh", ctypes.c_float),
        ("velocity", ctypes.c_float * 3),
        ("accG", ctypes.c_float * 3),
        ("wheelSlip", ctypes.c_float * 4),
        ("wheelLoad", ctypes.c_float * 4),
        ("wheelsPressure", ctypes.c_float * 4),
        ("wheelAngularSpeed", ctypes.c_float * 4),
        ("tyreWear", ctypes.c_float * 4),
        ("tyreDirtyLevel", ctypes.c_float * 4),
        ("tyreCoreTemperature", ctypes.c_float * 4),
        ("camberRAD", ctypes.c_float * 4),
        ("suspensionTravel", ctypes.c_float * 4),
        ("drs", ctypes.c_float),
        ("tc", ctypes.c_float),
        ("heading", ctypes.c_float),
        ("pitch", ctypes.c_float),
        ("roll", ctypes.c_float),
        ("cgHeight", ctypes.c_float),
        ("carDamage", ctypes.c_float * 5),
        ("numberOfTyresOut", ctypes.c_int),
        ("pitLimiterOn", ctypes.c_int),
        ("abs", ctypes.c_float),
        ("kersCharge", ctypes.c_float),
        ("kersInput", ctypes.c_float),
        ("autoShifterOn", ctypes.c_int),
        ("rideHeight", ctypes.c_float * 2),
        ("turboBoost", ctypes.c_float),
        ("ballast", ctypes.c_float),
        ("airDensity", ctypes.c_float),
        ("airTemp", ctypes.c_float),
        ("roadTemp", ctypes.c_float),
        ("localAngularVel", ctypes.c_float * 3),
        ("finalFF", ctypes.c_float),
        ("performanceMeter", ctypes.c_float),
        ("engineBrake", ctypes.c_int),
        ("ersRecoveryLevel", ctypes.c_int),
        ("ersPowerLevel", ctypes.c_int),
        ("ersHeatCharging", ctypes.c_int),
        ("ersIsCharging", ctypes.c_int),
        ("kersCurrentKJ", ctypes.c_float),
        ("drsAvailable", ctypes.c_int),
        ("drsEnabled", ctypes.c_int),
        ("brakeTemp", ctypes.c_float * 4),
        ("clutch", ctypes.c_float),
        ("tyreTempI", ctypes.c_float * 4),
        ("tyreTempM", ctypes.c_float * 4),
        ("tyreTempO", ctypes.c_float * 4),
        ("isAIControlled", ctypes.c_int),
        ("tyreContactPoint", ctypes.c_float * 12),
        ("tyreContactNormal", ctypes.c_float * 12),
        ("tyreContactHeading", ctypes.c_float * 12),
        ("brakeBias", ctypes.c_float),
        ("localVelocity", ctypes.c_float * 3),
    ]


class SPageFileGraphics(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("packetId", ctypes.c_int),
        ("status", ctypes.c_int),
        ("session", ctypes.c_int),
        ("currentTime", ctypes.c_wchar * 15),
        ("lastTime", ctypes.c_wchar * 15),
        ("bestTime", ctypes.c_wchar * 15),
        ("split", ctypes.c_wchar * 15),
        ("completedLaps", ctypes.c_int),
        ("position", ctypes.c_int),
        ("iCurrentTime", ctypes.c_int),
        ("iLastTime", ctypes.c_int),
        ("iBestTime", ctypes.c_int),
        ("sessionTimeLeft", ctypes.c_float),
        ("distanceTraveled", ctypes.c_float),
        ("isInPit", ctypes.c_int),
        ("currentSectorIndex", ctypes.c_int),
        ("lastSectorTime", ctypes.c_int),
        ("numberOfLaps", ctypes.c_int),
        ("tyreCompound", ctypes.c_wchar * 33),
        ("replayTimeMultiplier", ctypes.c_float),
        ("normalizedCarPosition", ctypes.c_float),
        ("carCoordinates", ctypes.c_float * 3),
        ("penaltyTime", ctypes.c_float),
        ("flag", ctypes.c_int),
        ("idealLineOn", ctypes.c_int),
        ("isInPitLane", ctypes.c_int),
        ("surfaceGrip", ctypes.c_float),
        ("mandatoryPitDone", ctypes.c_int),
        ("windSpeed", ctypes.c_float),
        ("windDirection", ctypes.c_float),
    ]


class SPageFileStatic(ctypes.Structure):
    _pack_ = 4
    _fields_ = [
        ("smVersion", ctypes.c_wchar * 15),
        ("acVersion", ctypes.c_wchar * 15),
        ("numberOfSessions", ctypes.c_int),
        ("numCars", ctypes.c_int),
        ("carModel", ctypes.c_wchar * 33),
        ("track", ctypes.c_wchar * 33),
        ("playerName", ctypes.c_wchar * 33),
        ("playerSurname", ctypes.c_wchar * 33),
        ("playerNick", ctypes.c_wchar * 33),
        ("sectorCount", ctypes.c_int),
        ("maxTorque", ctypes.c_float),
        ("maxPower", ctypes.c_float),
        ("maxRpm", ctypes.c_int),
        ("maxFuel", ctypes.c_float),
        ("suspensionMaxTravel", ctypes.c_float * 4),
        ("tyreRadius", ctypes.c_float * 4),
        ("maxTurboBoost", ctypes.c_float),
        ("airTemp", ctypes.c_float),
        ("roadTemp", ctypes.c_float),
        ("penaltiesEnabled", ctypes.c_int),
        ("aidFuelRate", ctypes.c_float),
        ("aidTireRate", ctypes.c_float),
        ("aidMechanicalDamage", ctypes.c_float),
        ("aidAllowTyreBlankets", ctypes.c_int),
        ("aidStability", ctypes.c_float),
        ("aidAutoClutch", ctypes.c_int),
        ("aidAutoBlip", ctypes.c_int),
        ("hasDRS", ctypes.c_int),
        ("hasERS", ctypes.c_int),
        ("hasKERS", ctypes.c_int),
        ("kersMaxJ", ctypes.c_float),
        ("engineBrakeSettingsCount", ctypes.c_int),
        ("ersPowerControllerCount", ctypes.c_int),
        ("trackSplineLength", ctypes.c_float),
        ("trackConfiguration", ctypes.c_wchar * 33),
        ("ersMaxJ", ctypes.c_float),
        ("isTimedRace", ctypes.c_int),
        ("hasExtraLap", ctypes.c_int),
        ("carSkin", ctypes.c_wchar * 33),
        ("reversedGridPositions", ctypes.c_int),
        ("pitWindowStart", ctypes.c_int),
        ("pitWindowEnd", ctypes.c_int),
    ]


def _kernel32():
    """Return kernel32 with 64-bit safe prototypes for the file mapping API."""

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenFileMappingW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.OpenFileMappingW.restype = ctypes.c_void_p
    kernel32.MapViewOfFile.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_size_t,
    ]
    kernel32.MapViewOfFile.restype = ctypes.c_void_p
    kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel32.UnmapViewOfFile.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    return kernel32


class _MappedFile(object):
    def __init__(self, name, structure):
        self.name = name
        self.structure = structure
        self._handle = None
        self._view = None
        self._pointer = None

    def open(self):
        if self._pointer is not None:
            return True
        try:
            kernel32 = _kernel32()
            handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.name)
            if not handle:
                return False
            pointer = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0)
            if not pointer:
                kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            self._view = pointer
            self._pointer = ctypes.cast(
                ctypes.c_void_p(pointer), ctypes.POINTER(self.structure)
            )
            return True
        except Exception:
            self._handle = None
            self._view = None
            self._pointer = None
            return False

    def close(self):
        try:
            kernel32 = _kernel32()
            if self._view:
                kernel32.UnmapViewOfFile(self._view)
            if self._handle:
                kernel32.CloseHandle(self._handle)
        except Exception:
            pass
        self._handle = None
        self._view = None
        self._pointer = None

    @property
    def is_open(self):
        return self._pointer is not None

    def read(self):
        if self._pointer is None:
            return None
        try:
            return self._pointer.contents
        except (ValueError, OSError):
            return None


def _four(values):
    out = []
    for index in range(4):
        out.append(round(float(values[index]), 1))
    return out


def _clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return high
    return value


class SimInfo(object):
    """Read-only view of the three AC shared-memory pages."""

    def __init__(self):
        self._physics = _MappedFile(PHYSICS_MAP, SPageFilePhysics)
        self._graphics = _MappedFile(GRAPHICS_MAP, SPageFileGraphics)
        self._static = _MappedFile(STATIC_MAP, SPageFileStatic)
        self._sector_times = []
        self._last_lap_sectors = []
        self._last_completed_laps = -1
        self._last_sector_index = -1

    def open(self):
        opened = self._physics.open()
        self._graphics.open()
        self._static.open()
        return opened

    def close(self):
        self._physics.close()
        self._graphics.close()
        self._static.close()

    @property
    def is_open(self):
        return self._physics.is_open

    def in_session(self):
        graphics = self._graphics.read()
        if graphics is None:
            return False
        return int(graphics.status) != _AC_STATUS_OFF

    def _track_sectors(self, graphics):
        """Maintain the current-lap and previous-lap sector splits.

        ``lastSectorTime`` holds the sector that just finished; a change of
        ``currentSectorIndex`` (or of ``completedLaps``) is the edge that
        tells us it belongs to the lap that just moved on.
        """

        laps = int(graphics.completedLaps)
        sector_index = int(graphics.currentSectorIndex)
        last_sector = int(graphics.lastSectorTime)

        if self._last_completed_laps < 0:
            self._last_completed_laps = laps
            self._last_sector_index = sector_index
        elif laps > self._last_completed_laps:
            if last_sector > 0:
                self._sector_times.append(last_sector)
            if self._sector_times:
                self._last_lap_sectors = list(self._sector_times[-3:])
            self._sector_times = []
            self._last_completed_laps = laps
            self._last_sector_index = sector_index
        elif sector_index != self._last_sector_index:
            if last_sector > 0:
                self._sector_times.append(last_sector)
                if len(self._sector_times) > 3:
                    self._sector_times = self._sector_times[-3:]
            self._last_sector_index = sector_index

    def snapshot(self):
        """Return one flat dict of everything the bridge needs, or ``None``."""

        physics = self._physics.read()
        if physics is None:
            return None
        static = self._static.read()
        graphics = self._graphics.read()

        gear = int(physics.gear)
        driver = ""
        max_fuel = 0.0
        if static is not None:
            driver = (static.playerNick or static.playerName or "").strip()
            max_fuel = float(static.maxFuel)

        laps = 0
        position = 0
        lap_time_ms = 0
        last_lap_ms = 0
        best_lap_ms = 0
        dist_m = 0.0
        norm_pos = 0.0
        sector_index = 0
        last_sector_ms = 0
        is_in_pit = False
        if graphics is not None:
            laps = int(graphics.completedLaps)
            position = int(graphics.position)
            lap_time_ms = int(graphics.iCurrentTime)
            last_lap_ms = int(graphics.iLastTime)
            best_lap_ms = int(graphics.iBestTime)
            dist_m = float(graphics.distanceTraveled)
            norm_pos = float(graphics.normalizedCarPosition)
            sector_index = int(graphics.currentSectorIndex)
            last_sector_ms = int(graphics.lastSectorTime)
            is_in_pit = bool(int(graphics.isInPit) or int(graphics.isInPitLane))
            self._track_sectors(graphics)

        # Surface temperature is the mean of inner / middle / outer readings.
        surface = []
        for index in range(4):
            mean = (
                float(physics.tyreTempI[index])
                + float(physics.tyreTempM[index])
                + float(physics.tyreTempO[index])
            ) / 3.0
            surface.append(round(mean, 1))

        wear = _four(physics.tyreWear)
        return {
            "gas": round(_clamp(float(physics.gas), 0.0, 1.0), 3),
            "brake": round(_clamp(float(physics.brake), 0.0, 1.0), 3),
            "clutch": round(_clamp(float(physics.clutch), 0.0, 1.0), 3),
            "steer": round(float(physics.steerAngle), 4),
            "speed_kmh": round(max(0.0, float(physics.speedKmh)), 2),
            "gear": gear,
            "tyre_temp": _four(physics.tyreCoreTemperature),
            "tyre_surface": surface,
            "tyre_wear": wear,
            "brake_temp": _four(physics.brakeTemp),
            "fuel": round(float(physics.fuel), 2),
            "max_fuel": round(max_fuel, 2),
            "driver": driver,
            "laps_completed": laps,
            "lap_time_ms": max(0, lap_time_ms),
            "last_lap_ms": max(0, last_lap_ms),
            "best_lap_ms": max(0, best_lap_ms),
            "dist_m": round(max(0.0, dist_m), 1),
            "norm_pos": round(_clamp(norm_pos, 0.0, 1.0), 4),
            "sector_index": sector_index,
            "last_sector_ms": max(0, last_sector_ms),
            "sectors": list(self._sector_times),
            "last_lap_sectors": list(self._last_lap_sectors),
            "is_in_pit": is_in_pit,
        }
