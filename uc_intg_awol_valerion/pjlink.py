"""Async PJLink (Class 1/2) client for AWOL Valerion projectors.

One short-lived TCP connection per command (the PJLink reference behaviour),
serialised through a lock. Handles the optional MD5 authentication handshake
and parses the AWOL Valerion responses.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from dataclasses import dataclass, field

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

_TIMEOUT = 4.0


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
    aspect_ratio_list: dict[str, str] = field(
        default_factory=lambda: {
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
    color_temperature_id: str | None = None
    color_temperature_list: dict[str, str] = field(
        default_factory=lambda: {
            "Warm 1": "0",
            "Warm 2": "1",
            "Standard": "2",
            "Cool": "3",
        }
    )
    dynamic_tone_mapping_id: str | None = None
    dynamic_tone_mapping_list: dict[str, str] = field(
        default_factory=lambda: {
            "Off": "0",
            "Low": "1",
            "High": "2",
        }
    )
    ebl_id: str | None = None
    ebl_list: dict[str, str] = field(default_factory=dict)
    fan_speed: str | None = None
    gamma_id: str | None = None
    gamma_list: dict[str, str] = field(
        default_factory=lambda: {
            "2.0": "0",
            "2.2": "1",
            "2.4": "2",
            "BT1886": "3",
            "SMTP2084": "4",
            "HLG": "5",
        }
    )
    laser_luminance: str | None = None
    motion_enhancement_id: str | None = None
    motion_enhancement_list: dict[str, str] = field(
        default_factory=lambda: {
            "Off": "0",
            "Custom": "1",
            "Film": "2",
            "Clear": "3",
            "Standard": "4",
            "Smooth": "5",
        }
    )
    picture_mode: str | None = None
    picture_mode_list: list[str] = field(default_factory=list)
    signal_info: SignalInfo | None = None
    temperature: str | None = None

    @property
    def source_list(self) -> list[str]:
        """Return a list of the available input sources."""
        return list(self.input_list.keys())

    @property
    def input(self) -> str | None:
        """Return the current pretty printed source."""
        if self.input_id is None:
            return None

        try:
            return list(self.input_list.keys())[
                list(self.input_list.values()).index(self.input_id)
            ]
        except ValueError:
            return None

    @property
    def aspect_ratio(self) -> str | None:
        """Return the current pretty printed aspect ratio."""
        if self.aspect_ratio_id is None:
            return None

        try:
            return list(self.aspect_ratio_list.keys())[
                list(self.aspect_ratio_list.values()).index(self.aspect_ratio_id)
            ]
        except ValueError:
            return None

    @property
    def color_temperature(self) -> str | None:
        """Return the current pretty printed color temperature."""
        if self.color_temperature_id is None:
            return None

        try:
            return list(self.color_temperature_list.keys())[
                list(self.color_temperature_list.values()).index(
                    self.color_temperature_id
                )
            ]
        except ValueError:
            return None

    @property
    def ebl(self) -> str | None:
        """Return the current pretty printed EBL mode."""
        if self.ebl_id is None:
            return None

        try:
            return list(self.ebl_list.keys())[
                list(self.ebl_list.values()).index(self.ebl_id)
            ]
        except ValueError:
            return None

    @property
    def dynamic_tone_mapping(self) -> str | None:
        """Return the current pretty printed dynamic tone mapping mode."""
        if self.dynamic_tone_mapping_id is None:
            return None

        try:
            return list(self.dynamic_tone_mapping_list.keys())[
                list(self.dynamic_tone_mapping_list.values()).index(
                    self.dynamic_tone_mapping_id
                )
            ]
        except ValueError:
            return None

    @property
    def allowed_dynamic_tone_mapping_list(self) -> list[str]:
        """Return the list of allowed dynamic tone mapping modes based on the current signal info."""
        if self.signal_info and self.signal_info.hdr is True:
            return list(self.dynamic_tone_mapping_list.keys())
        return []

    @property
    def gamma(self) -> str | None:
        """Return the current pretty printed Gamma mode."""
        if self.gamma_id is None:
            return None

        try:
            return list(self.gamma_list.keys())[
                list(self.gamma_list.values()).index(self.gamma_id)
            ]
        except ValueError:
            return None

    @property
    def allowed_gamma_list(self) -> list[str]:
        """Return the list of allowed gamma modes based on the current signal info."""
        if self.signal_info and self.signal_info.hdr is False:
            return list(self.gamma_list.keys())[:4]
        return []

    @property
    def motion_enhancement(self) -> str | None:
        """Return the current pretty printed motion enhancement mode."""
        if self.motion_enhancement_id is None:
            return None

        try:
            return list(self.motion_enhancement_list.keys())[
                list(self.motion_enhancement_list.values()).index(
                    self.motion_enhancement_id
                )
            ]
        except ValueError:
            return None

    @property
    def fan_rpm_values(self) -> tuple[str | None, str | None]:
        """Return the first two fan RPM values from the raw fan speed reply."""
        if self.fan_speed is None:
            return None, None

        values = self.fan_speed.split()
        fan_1 = values[0] if len(values) > 0 else None
        fan_2 = values[1] if len(values) > 1 else None
        return fan_1, fan_2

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
        if self.temperature is None:
            return None, None

        values = self.temperature.split()
        temp_1 = values[0] if len(values) > 0 else None
        temp_2 = values[1] if len(values) > 1 else None
        return temp_1, temp_2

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
            asyncio.open_connection(self._host, self._port), timeout=_TIMEOUT
        )
        try:
            greeting = (
                (await asyncio.wait_for(reader.read(64), timeout=_TIMEOUT))
                .decode("utf-8", errors="replace")
                .strip()
            )

            if greeting.startswith("PJLINK 1"):
                parts = greeting.split(" ")
                if len(parts) < 3:
                    raise PJLinkError("Malformed authentication challenge")
                seed = parts[2].strip()
                # PJLink class 1 authentication mandates MD5
                digest = hashlib.md5(  # noqa: S324
                    (self._password + seed).encode("utf-8")
                ).hexdigest()

                writer.write(f"{digest}\r".encode())
                await writer.drain()
                raw = await asyncio.wait_for(reader.read(256), timeout=_TIMEOUT)
                response = raw.decode("utf-8", errors="replace").strip()
                if "PJLINK ERRA" in response:
                    raise PJLinkAuthError("Invalid PJLink password")
            elif greeting.startswith("PJLINK ERRA"):
                raise PJLinkAuthError("Authentication required")

            return PJLinkClient._Session(reader=reader, writer=writer)
        except Exception:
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
        raw = await asyncio.wait_for(session.reader.read(256), timeout=_TIMEOUT)
        response = raw.decode("utf-8", errors="replace").strip()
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
    def _value(response: str) -> str | None:
        """Extract the value from an ``%<cmd>=<value>`` reply."""
        if "=" not in response:
            return None
        return response.split("=", 1)[1].strip()

    @staticmethod
    def _is_err(value: str | None) -> bool:
        return value is None or value.upper().startswith("ERR")

    # -- high-level queries -------------------------------------------------
    async def test(self) -> bool:
        """Return True if the projector answers a power query (validates setup)."""
        return (
            await self._send_and_get_value(AwolValerionCommands.GET_POWER) is not None
        )

    async def get_power(self) -> AwolValerionStates:
        """Return the projector's current power state."""
        value = await self._send_and_get_value(AwolValerionCommands.GET_POWER)
        if value is None:
            return AwolValerionStates.UNAVAILABLE
        return PJLINK_POWER.get(value, AwolValerionStates.UNAVAILABLE)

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

            try:
                power_value = await self._send_and_get_value_on_session(
                    session, AwolValerionCommands.GET_POWER
                )
                if power_value is None:
                    status.power = AwolValerionStates.UNAVAILABLE
                else:
                    status.power = PJLINK_POWER.get(
                        power_value, AwolValerionStates.UNAVAILABLE
                    )
                status.reachable = status.power != AwolValerionStates.UNAVAILABLE

                if status.power in (AwolValerionStates.ON, AwolValerionStates.UNKNOWN):
                    status.input_id = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_INPUT
                    )
                    status.muted = (
                        await self._send_and_get_value_on_session(
                            session, AwolValerionCommands.GET_AVMUTE
                        )
                        in AVMUTE_MUTED
                    )
                    volume_value = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_VOLUME
                    )
                    status.volume = 0 if volume_value is None else int(volume_value)
                    status.input_resolution = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_INPUT_RESOLUTION
                    )
                    status.aspect_ratio_id = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_ASPECT_RATIO
                    )
                    status.color_temperature_id = (
                        await self._send_and_get_value_on_session(
                            session, AwolValerionCommands.GET_COLOR_TEMPERATURE
                        )
                    )
                    status.dynamic_tone_mapping_id = (
                        await self._send_and_get_value_on_session(
                            session, AwolValerionCommands.GET_DYNAMIC_TONE_MAPPING
                        )
                    )
                    status.ebl_id = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_EBL
                    )
                    status.fan_speed = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_FAN_SPEED
                    )
                    status.gamma_id = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_GAMMA
                    )
                    status.laser_luminance = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_LASER_LUMINANCE
                    )
                    status.motion_enhancement_id = (
                        await self._send_and_get_value_on_session(
                            session, AwolValerionCommands.GET_MOTION_ENHANCEMENT
                        )
                    )
                    status.picture_mode = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_PICTURE_MODE
                    )
                    status.signal_info = await self._get_signal_info_on_session(session)
                    status.temperature = await self._send_and_get_value_on_session(
                        session, AwolValerionCommands.GET_TEMPERATURE
                    )
                    status.picture_mode_list = (
                        await self._get_picture_mode_list_on_session(session)
                    )
            except PJLinkAuthError:
                raise
            except TimeoutError, OSError, PJLinkError:
                pass
            finally:
                await self._close_session(session)
        return status

    async def get_identity(self) -> PJLinkIdentity:
        """Query the static device information (name, model, inputs...)."""
        identity = PJLinkIdentity()
        async with self._lock:
            session = await self._open_session()
            try:

                async def _q(command: str) -> str:
                    value = await self._send_and_get_value_on_session(session, command)
                    return "" if value is None else value

                identity.name = await _q(AwolValerionCommands.GET_NAME)
                identity.manufacturer = await _q(AwolValerionCommands.GET_MANUFACTURER)
                identity.product = await _q(AwolValerionCommands.GET_PRODUCT)
                identity.other_info = await _q(AwolValerionCommands.GET_OTHER_INFO)
                identity.sw_version = await _q(AwolValerionCommands.GET_SW_VERSION)
                identity.rec_resolution = await _q(
                    AwolValerionCommands.GET_REC_RESOLUTION
                )
                identity.input_ids = (
                    await _q(AwolValerionCommands.GET_INPUT_LIST)
                ).split()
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
        await self._send(AwolValerionCommands.SET_INPUT.format(code=code))

    async def set_mute(self, muted: bool) -> None:
        """Mute/unmute the projector's audio output."""
        await self._send(
            AwolValerionCommands.SET_MUTE_ON
            if muted
            else AwolValerionCommands.SET_MUTE_OFF
        )

    async def _get_picture_mode_list_on_session(self, session: _Session) -> list[str]:
        picture_modes = await self._send_and_get_value_on_session(
            session, AwolValerionCommands.GET_PICTURE_MODE_LIST
        )
        if picture_modes is not None:
            return picture_modes.split(",")
        return []

    async def _get_signal_info_on_session(self, session: _Session) -> SignalInfo | None:
        raw_signal_info = await self._send_and_get_value_on_session(
            session, AwolValerionCommands.GET_SIGNAL_INFO
        )
        if raw_signal_info is not None:
            components = raw_signal_info.split(" ")
            if len(components) == 6:
                hdr = components[4] != "0"
                color_space = components[1]
                resolution = components[0]
                return SignalInfo(hdr, color_space, resolution)
        return None

    async def send_raw(self, command: str) -> str:
        """Send a raw PJLink command string (e.g. ``%1INPT 32``) and return the reply.

        :raises PJLinkError: if the projector answers with an error code.
        """
        response = await self._send(command)
        value = self._value(response)
        if value is not None and self._is_err(value):
            raise PJLinkError(f"Projector rejected '{command}': {response}")
        return response
