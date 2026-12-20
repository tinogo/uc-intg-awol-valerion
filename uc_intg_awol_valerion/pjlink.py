"""Async PJLink (Class 1/2) client for AWOL Valerion projectors.

One short-lived TCP connection per command (the PJLink reference behaviour),
serialised through a lock. Handles the optional MD5 authentication handshake
and parses the AWOL Valerion responses.
"""

import asyncio
import contextlib
import functools
import hashlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from uc_intg_awol_valerion.const import (
    AwolValerionCommands,
    AwolValerionStates,
)

_LOG = logging.getLogger(__name__)

# PJLink power reply codes (from ``%1POWR ?`` / ``%1POWR=<n>``)
# PJLink power reply codes (from ``%1POWR ?`` / ``%1POWR=<n>``)
PJLINK_POWER = {
    "0": AwolValerionStates.OFF,  # standby
    "1": AwolValerionStates.ON,  # on
    "2": AwolValerionStates.OFF,  # off
}

# PJLink AV-mute reply codes (``%1AVMT=<n>``): 30 off, 11 video, 21 audio, 31 audio
# and video muted. Only the audio mute counts as muted.
AVMUTE_MUTED = {"21", "31"}

INPUT_NAMES: dict[str, str] = {
    "30": "Home",
    "31": "HDMI 1",
    "32": "HDMI 2",
    "33": "HDMI 3",
    "34": "DP",
    "35": "AV",
}
EBL_LIST_VALERION: dict[str, str] = {
    "Off": "0",
    "Low": "1",
    "Medium": "2",
    "High": "3",
}
EBL_LIST_AETHERION: dict[str, str] = {"Off": "0", "On": "4"}

ASPECT_RATIO_LIST: Mapping[str, str] = MappingProxyType(
    {
        "Auto": "0",
        "4:3": "1",
        "Zoom": "2",
        "16:9": "3",
        "21:9": "4",
        "32:9": "5",
        "Anamorphic: 16:9": "6",
        "Anamorphic: 2.39:1": "7",
        "Anamorphic: 1.85:1": "8",
        "Anamorphic: 2.0:1": "9",
    }
)

COLOR_TEMPERATURE_LIST: Mapping[str, str] = MappingProxyType(
    {
        "Warm 1": "0",
        "Warm 2": "1",
        "Standard": "2",
        "Cool": "3",
    }
)

DYNAMIC_TONE_MAPPING_LIST: Mapping[str, str] = MappingProxyType(
    {
        "Off": "0",
        "Low": "1",
        "High": "2",
    }
)

GAMMA_LIST: Mapping[str, str] = MappingProxyType(
    {
        "2.0": "0",
        "2.2": "1",
        "2.4": "2",
        "BT1886": "3",
        "SMTP2084": "4",
        "HLG": "5",
    }
)

# SMTP2084 (PQ) and HLG are HDR transfer functions; only these apply to SDR content.
SDR_GAMMA_LIST = ("2.0", "2.2", "2.4", "BT1886")

MOTION_ENHANCEMENT_LIST: Mapping[str, str] = MappingProxyType(
    {
        "Off": "0",
        "Custom": "1",
        "Film": "2",
        "Clear": "3",
        "Standard": "4",
        "Smooth": "5",
    }
)

_TIMEOUT = 4.0


def _name_of(options: Mapping[str, str], code: str | None) -> str | None:
    """Return the name of the option with the given code, or ``None`` if unknown."""
    return next((name for name, value in options.items() if value == code), None)


def _first_two(raw: str | None) -> tuple[str | None, str | None]:
    """Return the first two whitespace-separated values, or ``None`` for missing ones."""
    first, second, *_ = [*(raw.split() if raw is not None else []), None, None]
    return first, second


def _power_state(value: str | None) -> AwolValerionStates:
    """Map a power reply value to the projector state."""
    return PJLINK_POWER.get(value, AwolValerionStates.UNAVAILABLE)


def _parse_picture_mode_list(value: str | None) -> list[str]:
    """Split the comma-separated picture mode reply."""
    return value.split(",") if value is not None else []


def _parse_signal_info(value: str | None) -> SignalInfo | None:
    """Parse the signal info reply ``<resolution> <color space> _ _ <hdr> _``."""
    if value is None:
        return None
    match value.split(" "):
        case [resolution, color_space, _, _, hdr, _]:
            return SignalInfo(hdr != "0", color_space, resolution)
    return None


class PJLinkError(Exception):
    """Raised for PJLink protocol-level failures (auth, ERR responses)."""


class PJLinkAuthError(PJLinkError):
    """Raised when the projector rejects the supplied PJLink password."""


@dataclass
class SignalInfo:
    """Contains the current signal info of the currently playing media."""

    hdr: bool = False
    color_space: str = ""
    resolution: str = ""

    @property
    def pretty_print(self) -> str:
        """Return a human-friendly string representation of the signal info."""
        hdr_str = "HDR" if self.hdr else "SDR"

        match self.color_space:
            case "0":
                color_space_str = "Rec.709"
            case "2":
                color_space_str = "BT.2020"
            case _:
                color_space_str = self.color_space

        return f"{self.resolution} | {hdr_str} | {color_space_str}"


@dataclass
class PJLinkStatus:
    """A polled snapshot of the projector's dynamic state."""

    power: AwolValerionStates = AwolValerionStates.UNAVAILABLE
    reachable: bool = False
    input_id: str | None = None
    input_list: dict[str, str] = field(default_factory=dict)
    muted: bool = False
    volume: int = 0
    input_resolution: str | None = None
    aspect_ratio_id: str | None = None
    color_temperature_id: str | None = None
    dynamic_tone_mapping_id: str | None = None
    ebl_id: str | None = None
    ebl_list: dict[str, str] = field(default_factory=dict)
    fan_speed: str | None = None
    gamma_id: str | None = None
    laser_luminance: str | None = None
    motion_enhancement_id: str | None = None
    picture_mode: str | None = None
    picture_mode_list: list[str] = field(default_factory=list)
    signal_info: SignalInfo | None = None
    temperature: str | None = None

    @property
    def aspect_ratio_list(self) -> Mapping[str, str]:
        """Return the available aspect ratio options by name."""
        return ASPECT_RATIO_LIST

    @property
    def color_temperature_list(self) -> Mapping[str, str]:
        """Return the available color temperature options by name."""
        return COLOR_TEMPERATURE_LIST

    @property
    def dynamic_tone_mapping_list(self) -> Mapping[str, str]:
        """Return the available dynamic tone mapping options by name."""
        return DYNAMIC_TONE_MAPPING_LIST

    @property
    def gamma_list(self) -> Mapping[str, str]:
        """Return the available gamma options by name."""
        return GAMMA_LIST

    @property
    def motion_enhancement_list(self) -> Mapping[str, str]:
        """Return the available motion enhancement options by name."""
        return MOTION_ENHANCEMENT_LIST

    @property
    def source_list(self) -> list[str]:
        """Return a list of the available input sources."""
        return list(self.input_list.keys())

    @property
    def input(self) -> str | None:
        """Return the current pretty printed source."""
        return _name_of(self.input_list, self.input_id)

    @property
    def aspect_ratio(self) -> str | None:
        """Return the current pretty printed aspect ratio."""
        return _name_of(self.aspect_ratio_list, self.aspect_ratio_id)

    @property
    def color_temperature(self) -> str | None:
        """Return the current pretty printed color temperature."""
        return _name_of(self.color_temperature_list, self.color_temperature_id)

    @property
    def ebl(self) -> str | None:
        """Return the current pretty printed EBL mode."""
        return _name_of(self.ebl_list, self.ebl_id)

    @property
    def dynamic_tone_mapping(self) -> str | None:
        """Return the current pretty printed dynamic tone mapping mode."""
        return _name_of(self.dynamic_tone_mapping_list, self.dynamic_tone_mapping_id)

    @property
    def allowed_dynamic_tone_mapping_list(self) -> list[str]:
        """Return the list of allowed dynamic tone mapping modes based on the current signal info."""
        if self.signal_info and self.signal_info.hdr is True:
            return list(self.dynamic_tone_mapping_list.keys())
        return []

    @property
    def gamma(self) -> str | None:
        """Return the current pretty printed Gamma mode."""
        return _name_of(self.gamma_list, self.gamma_id)

    @property
    def allowed_gamma_list(self) -> list[str]:
        """Return the list of allowed gamma modes based on the current signal info."""
        if self.signal_info and self.signal_info.hdr is False:
            return list(SDR_GAMMA_LIST)
        return []

    @property
    def motion_enhancement(self) -> str | None:
        """Return the current pretty printed motion enhancement mode."""
        return _name_of(self.motion_enhancement_list, self.motion_enhancement_id)

    @property
    def fan_rpm_values(self) -> tuple[str | None, str | None]:
        """Return the first two fan RPM values from the raw fan speed reply."""
        return _first_two(self.fan_speed)

    @property
    def fan_speed_display(self) -> str | None:
        """Return a human-friendly fan speed string for FAN 1 and FAN 2."""
        fan_1, fan_2 = self.fan_rpm_values
        if fan_1 is None or fan_2 is None:
            return None
        return f"F1: {fan_1} RPM, F2: {fan_2} RPM"

    @property
    def temperature_values(self) -> tuple[str | None, str | None]:
        """Return the first two temperature values from the raw temperature reply."""
        return _first_two(self.temperature)

    @property
    def temperature_display(self) -> str | None:
        """Return a human-friendly temperature string for Temp 1 and Temp 2."""
        temp_1, temp_2 = self.temperature_values
        if temp_1 is None or temp_2 is None:
            return None
        return f"T1: {temp_1}°C, T2: {temp_2}°C"


@dataclass
class PJLinkIdentity:
    """Static device information (queried once)."""

    name: str = ""
    manufacturer: str = ""
    product: str = ""
    other_info: str = ""
    sw_version: str = ""
    rec_resolution: str = ""
    input_ids: list[str] = field(default_factory=list)

    @property
    def is_aetherion(self) -> bool:
        """Return True if the product name (``%1INF2``) identifies an Aetherion."""
        return "aetherion" in self.product.casefold()

    def apply_to_status(self, status: PJLinkStatus) -> None:
        """Adapt the status' model-dependent option lists to this projector."""
        status.ebl_list = dict(
            EBL_LIST_AETHERION if self.is_aetherion else EBL_LIST_VALERION
        )
        status.input_list = {
            INPUT_NAMES.get(code, f"Input {code}"): code for code in self.input_ids
        }


class PJLinkClient:
    """Talks PJLink to a single projector."""

    def __init__(self, host: str, port: int, password: str = "") -> None:
        """Initialize the client."""
        self._host = host
        self._port = port
        self._password = password or ""
        self._lock = asyncio.Lock()
        self._identity = PJLinkIdentity()

    @property
    def host(self) -> str:
        """Return the host address."""
        return self._host

    async def _send_and_get_value(self, command: str) -> str | None:
        """Send a command and get its value."""
        response = await self._send(command)
        value = self._value(response)
        if self._is_err(value):
            return None
        return value

    @dataclass
    class _Session:
        reader: asyncio.StreamReader
        writer: asyncio.StreamWriter

    async def _send(self, command: str) -> str:
        """Open a connection, (optionally) authenticate, send one command, read reply."""
        async with self._lock:
            session = await self._open_session()
            try:
                return await self._send_on_session(session, command)
            finally:
                await self._close_session(session)

    async def _open_session(self) -> _Session:
        """Open one authenticated PJLink session."""
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self._host, self._port),  # pragma: no mutate
            timeout=_TIMEOUT,
        )
        try:
            greeting = await self._read_line(reader)

            if greeting.startswith("PJLINK 1"):
                parts = greeting.split(" ")
                if len(parts) < 3:
                    raise PJLinkError("Malformed authentication challenge")
                seed = parts[2].strip()
                # PJLink class 1 authentication mandates MD5
                digest = hashlib.md5(  # noqa: S324
                    (self._password + seed).encode("utf-8")  # pragma: no mutate
                ).hexdigest()

                writer.write(f"{digest}\r".encode())
                await writer.drain()
                response = await self._read_line(reader)
                if "PJLINK ERRA" in response:
                    raise PJLinkAuthError("Invalid PJLink password")
            elif greeting.startswith("PJLINK ERRA"):
                raise PJLinkAuthError("Authentication required")

            return PJLinkClient._Session(reader=reader, writer=writer)
        except BaseException:  # also close the connection if the caller cancels
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            raise

    async def _close_session(self, session: _Session) -> None:
        """Close an open PJLink session."""
        session.writer.close()
        with contextlib.suppress(Exception):
            await session.writer.wait_closed()

    async def _send_on_session(self, session: _Session, command: str) -> str:
        """Send one command over an already-open PJLink session."""
        _LOG.debug("[%s] Sending: %s", self._host, command)
        session.writer.write(f"{command}\r".encode())
        await session.writer.drain()
        response = await self._read_line(session.reader)
        _LOG.debug("[%s] Received: %s", self._host, response)
        if "PJLINK ERRA" in response:
            raise PJLinkAuthError("Invalid PJLink password")
        return response

    async def _send_and_get_value_on_session(
        self, session: _Session, command: str
    ) -> str | None:
        """Send a command on an open session and return its parsed value."""
        response = await self._send_on_session(session, command)
        value = self._value(response)
        if self._is_err(value):
            return None
        return value

    @staticmethod
    async def _read_line(reader: asyncio.StreamReader) -> str:
        """Read one carriage-return terminated line, or what arrived before EOF.

        :raises ConnectionError: if the projector closed the connection without a reply.
        """
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r"), timeout=_TIMEOUT)
        except asyncio.IncompleteReadError as err:
            if not err.partial:
                raise ConnectionError("Connection closed by the projector") from err
            raw = err.partial
        return raw.decode("utf-8", errors="replace").strip()  # pragma: no mutate

    @staticmethod
    def _value(response: str) -> str | None:
        """Extract the value from an ``%<cmd>=<value>`` reply."""
        if "=" not in response:
            return None
        return response.split("=", 1)[1].strip()

    @staticmethod
    def _is_err(value: str | None) -> bool:
        return value is None or value.upper().startswith("ERR")

    # -- high-level queries -------------------------------------------------
    async def is_reachable(self) -> bool:
        """Return True if the projector answers a power query (validates setup)."""
        return (
            await self._send_and_get_value(AwolValerionCommands.GET_POWER) is not None
        )

    async def get_power(self) -> AwolValerionStates:
        """Return the projector's current power state."""
        return _power_state(
            await self._send_and_get_value(AwolValerionCommands.GET_POWER)
        )

    async def poll(self) -> PJLinkStatus:
        """Fetch a full dynamic snapshot; sets ``reachable`` on TCP success."""
        status = PJLinkStatus()
        self._identity.apply_to_status(status)
        async with self._lock:
            try:
                session = await self._open_session()
            except PJLinkAuthError:
                raise
            except (TimeoutError, OSError, PJLinkError) as err:
                _LOG.debug("[%s] PJLink unreachable: %s", self._host, err)
                return status

            query = functools.partial(self._send_and_get_value_on_session, session)
            try:
                status.power = _power_state(await query(AwolValerionCommands.GET_POWER))
                status.reachable = status.power != AwolValerionStates.UNAVAILABLE
                if status.power in (AwolValerionStates.ON, AwolValerionStates.UNKNOWN):
                    await self._read_details(query, status)
            except PJLinkAuthError:
                raise
            except (TimeoutError, OSError, PJLinkError) as err:
                # Keep the values read so far; the next poll reads them all again.
                _LOG.debug("[%s] Poll aborted: %s", self._host, err)
            finally:
                await self._close_session(session)
        return status

    @staticmethod
    async def _read_details(
        query: Callable[[str], Awaitable[str | None]], status: PJLinkStatus
    ) -> None:
        """Read the state that the projector only reports while it is on."""
        status.input_id = await query(AwolValerionCommands.GET_INPUT)
        status.muted = await query(AwolValerionCommands.GET_AVMUTE) in AVMUTE_MUTED
        volume = await query(AwolValerionCommands.GET_VOLUME)
        status.volume = 0 if volume is None else int(volume)
        status.input_resolution = await query(AwolValerionCommands.GET_INPUT_RESOLUTION)
        status.aspect_ratio_id = await query(AwolValerionCommands.GET_ASPECT_RATIO)
        status.color_temperature_id = await query(
            AwolValerionCommands.GET_COLOR_TEMPERATURE
        )
        status.dynamic_tone_mapping_id = await query(
            AwolValerionCommands.GET_DYNAMIC_TONE_MAPPING
        )
        status.ebl_id = await query(AwolValerionCommands.GET_EBL)
        status.fan_speed = await query(AwolValerionCommands.GET_FAN_SPEED)
        status.gamma_id = await query(AwolValerionCommands.GET_GAMMA)
        status.laser_luminance = await query(AwolValerionCommands.GET_LASER_LUMINANCE)
        status.motion_enhancement_id = await query(
            AwolValerionCommands.GET_MOTION_ENHANCEMENT
        )
        status.picture_mode = await query(AwolValerionCommands.GET_PICTURE_MODE)
        status.signal_info = _parse_signal_info(
            await query(AwolValerionCommands.GET_SIGNAL_INFO)
        )
        status.temperature = await query(AwolValerionCommands.GET_TEMPERATURE)
        status.picture_mode_list = _parse_picture_mode_list(
            await query(AwolValerionCommands.GET_PICTURE_MODE_LIST)
        )

    async def get_identity(self) -> PJLinkIdentity:
        """Query the static device information (name, model, inputs...)."""
        identity = PJLinkIdentity()
        async with self._lock:
            session = await self._open_session()
            query = functools.partial(self._send_and_get_value_on_session, session)
            try:
                identity.name = await query(AwolValerionCommands.GET_NAME) or ""
                identity.manufacturer = (
                    await query(AwolValerionCommands.GET_MANUFACTURER) or ""
                )
                identity.product = await query(AwolValerionCommands.GET_PRODUCT) or ""
                identity.other_info = (
                    await query(AwolValerionCommands.GET_OTHER_INFO) or ""
                )
                identity.sw_version = (
                    await query(AwolValerionCommands.GET_SW_VERSION) or ""
                )
                identity.rec_resolution = (
                    await query(AwolValerionCommands.GET_REC_RESOLUTION) or ""
                )
                input_list = await query(AwolValerionCommands.GET_INPUT_LIST)
                identity.input_ids = input_list.split() if input_list else []
            finally:
                await self._close_session(session)

        self._identity = identity
        return identity

    # -- commands -----------------------------------------------------------
    async def power_on(self) -> None:
        """Power on the projector."""
        await self._send(AwolValerionCommands.SET_POWER_ON)

    async def power_off(self) -> None:
        """Power off the projector."""
        await self._send(AwolValerionCommands.SET_POWER_OFF)

    async def select_input(self, code: str) -> None:
        """Select a different input."""
        await self._send(AwolValerionCommands.SET_INPUT.format(code))

    async def set_mute(self, muted: bool) -> None:
        """Mute/unmute the projector's audio output."""
        await self._send(
            AwolValerionCommands.SET_MUTE_ON
            if muted
            else AwolValerionCommands.SET_MUTE_OFF
        )

    async def send_raw(self, command: str) -> str:
        """Send a raw PJLink command string (e.g. ``%1INPT 32``) and return the reply.

        :raises PJLinkError: if the projector answers with an error code.
        """
        response = await self._send(command)
        value = self._value(response)
        if value is not None and self._is_err(value):
            raise PJLinkError(f"Projector rejected '{command}': {response}")
        return response
