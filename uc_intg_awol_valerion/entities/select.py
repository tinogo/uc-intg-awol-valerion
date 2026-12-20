"""
Select Entity.

:license: Mozilla Public License Version 2.0, see LICENSE for more details.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ucapi import EntityTypes, Select, StatusCodes
from ucapi.select import Attributes as SelectAttr
from ucapi.select import Commands as SelectCommands
from ucapi.select import States
from ucapi_framework import Entity, create_entity_id

from uc_intg_awol_valerion.const import (
    AwolValerionCommands,
    AwolValerionStates,
)
from uc_intg_awol_valerion.device import AwolValerionDevice

_LOG = logging.getLogger(__name__)

_MAX_LASER_LUMINANCE = 10
_MIN_EBL_LASER_LUMINANCE = 6

_SELECT_STATE_MAPPING = {
    AwolValerionStates.ON: States.ON,
    AwolValerionStates.OFF: States.UNAVAILABLE,
    AwolValerionStates.UNAVAILABLE: States.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: States.UNKNOWN,
}


class SelectType(StrEnum):
    """Defines the supported select types for AWOL Valerion projectors."""

    COLOR_TEMPERATURE = "color_temperature"
    DYNAMIC_TONE_MAPPING = "dynamic_tone_mapping"
    EBL = "ebl"
    GAMMA = "gamma"
    LASER_LUMINANCE = "laser_luminance"
    MOTION_ENHANCEMENT = "motion_enhancement"
    PICTURE_MODE = "picture_mode"


@dataclass(frozen=True)
class SelectConfig:
    """Configuration for one select type."""

    label: str
    command_template: str
    get_current_option: Callable[[AwolValerionDevice], str | None]
    get_options: Callable[[AwolValerionDevice], list[str]]
    map_option_to_device_value: Callable[[AwolValerionDevice, str], str]
    is_available: Callable[[AwolValerionDevice], bool] = lambda _device: True


def _is_ebl_available(device: AwolValerionDevice) -> bool:
    """Return whether EBL can be used; Valerions require a high laser luminance."""
    if device.identity.is_aetherion:
        return True
    luminance = device.status.laser_luminance
    if luminance is None or not luminance.strip().isdigit():
        return True
    return int(luminance) >= _MIN_EBL_LASER_LUMINANCE


SELECT_CONFIGS: dict[SelectType, SelectConfig] = {
    SelectType.COLOR_TEMPERATURE: SelectConfig(
        label="Color Temperature",
        command_template=AwolValerionCommands.SET_COLOR_TEMPERATURE,
        get_current_option=lambda device: device.status.color_temperature,
        get_options=lambda device: list(device.status.color_temperature_list.keys()),
        map_option_to_device_value=lambda device, option: (
            device.status.color_temperature_list[option]
        ),
    ),
    SelectType.DYNAMIC_TONE_MAPPING: SelectConfig(
        label="Dynamic Tone Mapping",
        command_template=AwolValerionCommands.SET_DYNAMIC_TONE_MAPPING,
        get_current_option=lambda device: device.status.dynamic_tone_mapping,
        get_options=lambda device: device.status.allowed_dynamic_tone_mapping_list,
        map_option_to_device_value=lambda device, option: (
            device.status.dynamic_tone_mapping_list[option]
        ),
    ),
    SelectType.EBL: SelectConfig(
        label="EBL",
        command_template=AwolValerionCommands.SET_EBL,
        get_current_option=lambda device: device.status.ebl,
        get_options=lambda device: list(device.status.ebl_list.keys()),
        map_option_to_device_value=lambda device, option: device.status.ebl_list[
            option
        ],
        is_available=_is_ebl_available,
    ),
    SelectType.GAMMA: SelectConfig(
        label="Gamma",
        command_template=AwolValerionCommands.SET_GAMMA,
        get_current_option=lambda device: device.status.gamma,
        get_options=lambda device: device.status.allowed_gamma_list,
        map_option_to_device_value=lambda device, option: device.status.gamma_list[
            option
        ],
    ),
    SelectType.MOTION_ENHANCEMENT: SelectConfig(
        label="Motion Enhancement",
        command_template=AwolValerionCommands.SET_MOTION_ENHANCEMENT,
        get_current_option=lambda device: device.status.motion_enhancement,
        get_options=lambda device: list(device.status.motion_enhancement_list.keys()),
        map_option_to_device_value=lambda device, option: (
            device.status.motion_enhancement_list[option]
        ),
    ),
    SelectType.LASER_LUMINANCE: SelectConfig(
        label="Laser Luminance",
        command_template=AwolValerionCommands.SET_LASER_LUMINANCE,
        get_current_option=lambda device: device.status.laser_luminance,
        get_options=lambda _device: [
            str(value) for value in range(_MAX_LASER_LUMINANCE + 1)
        ],
        map_option_to_device_value=lambda _device, option: option,
    ),
    SelectType.PICTURE_MODE: SelectConfig(
        label="Picture Mode",
        command_template=AwolValerionCommands.SET_PICTURE_MODE,
        get_current_option=lambda device: device.status.picture_mode,
        get_options=lambda device: list(device.status.picture_mode_list),
        map_option_to_device_value=lambda _device, option: option,
    ),
}


def _neighbor(
    options: list[str], current: str | None, step: int, *, cycle: bool
) -> str | None:
    """Return the option next to the current one, or ``None`` at the end of the list."""
    if current not in options:
        return None
    index = options.index(current) + step
    if 0 <= index < len(options):
        return options[index]
    return options[index % len(options)] if cycle else None


class AwolValerionSelect(Select, Entity):
    """Select Entity for AWOL Valerion projectors."""

    def __init__(
        self,
        device: AwolValerionDevice,
        select_type: SelectType,
    ) -> None:
        """Initialize the select entity."""
        self._device = device
        self._select_config = SELECT_CONFIGS[select_type]
        identifier = create_entity_id(
            EntityTypes.SELECT, device.identifier, select_type
        )

        _LOG.debug("Initializing select: %s", identifier)

        super().__init__(
            identifier=identifier,
            name=f"{device.name} Select: {self._select_config.label}",
            attributes={},
            cmd_handler=self.handle_command,
        )

        self.subscribe_to_device(device)

    async def handle_command(
        self,
        entity: Select,
        cmd_id: str,
        params: dict[str, Any] | None,
        _: Any | None = None,
    ) -> StatusCodes:
        """Handle select commands from the remote."""
        _LOG.debug(
            "[%s] Received command for select entity: %s %s",
            entity.id,
            cmd_id,
            params if params else "",
        )

        return await self._handle_select_command(cmd_id, params or {})

    def _get_select_attributes(self) -> dict[str, Any]:
        """Build UC API attributes from the active select config."""
        state = _SELECT_STATE_MAPPING[self._device.state]
        if state == States.ON and not self._select_config.is_available(self._device):
            state = States.UNAVAILABLE
        return {
            SelectAttr.STATE: state,
            SelectAttr.CURRENT_OPTION: self._select_config.get_current_option(
                self._device
            ),
            SelectAttr.OPTIONS: self._select_config.get_options(self._device),
        }

    async def _handle_select_command(
        self, cmd_id: str, params: dict[str, Any]
    ) -> StatusCodes:
        options = self._select_config.get_options(self._device)
        current_option = self._select_config.get_current_option(self._device)
        cycle = bool(params.get("cycle"))

        match cmd_id:
            case SelectCommands.SELECT_OPTION:
                target_option = params.get("option")
                if target_option not in options:
                    _LOG.warning("Unknown option for select: %s", target_option)
                    return StatusCodes.BAD_REQUEST

            case SelectCommands.SELECT_FIRST:
                target_option = options[0] if options else None

            case SelectCommands.SELECT_LAST:
                target_option = options[-1] if options else None

            case SelectCommands.SELECT_NEXT:
                target_option = _neighbor(options, current_option, 1, cycle=cycle)

            case SelectCommands.SELECT_PREVIOUS:
                target_option = _neighbor(options, current_option, -1, cycle=cycle)

            case _:
                _LOG.warning("Unhandled command: %s", cmd_id)
                return StatusCodes.NOT_IMPLEMENTED

        if target_option is None:
            return StatusCodes.OK

        device_value = self._select_config.map_option_to_device_value(
            self._device, target_option
        )
        command = self._select_config.command_template.format(device_value)
        if not await self._device.send_raw(command):
            return StatusCodes.SERVER_ERROR
        return StatusCodes.OK

    def map_entity_states(self, device_state: AwolValerionStates) -> States:
        """Convert a device-specific state to a UC API entity state."""
        return _SELECT_STATE_MAPPING[device_state]

    async def sync_state(self) -> None:
        """Update the select attributes."""
        self.update(self._get_select_attributes())
