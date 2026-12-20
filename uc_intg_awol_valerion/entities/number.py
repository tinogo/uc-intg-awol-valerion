"""
Number Entity.

:license: Mozilla Public License Version 2.0, see LICENSE for more details.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ucapi import EntityTypes, Number, StatusCodes
from ucapi.number import Attributes as NumberAttr
from ucapi.number import Commands as NumberCommands
from ucapi.number import DisplayMode, Options, States
from ucapi.number import Features as NumberFeatures
from ucapi_framework import Entity, create_entity_id

from uc_intg_awol_valerion.const import (
    AwolValerionCommands,
    AwolValerionStates,
)
from uc_intg_awol_valerion.device import AwolValerionDevice

_LOG = logging.getLogger(__name__)

_NUMBER_STATE_MAPPING = {
    AwolValerionStates.ON: States.ON,
    AwolValerionStates.OFF: States.UNAVAILABLE,
    AwolValerionStates.UNAVAILABLE: States.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: States.UNKNOWN,
}


class NumberType(StrEnum):
    """Defines the supported number types for AWOL Valerion projectors."""

    LASER_LUMINANCE = "laser_luminance"


@dataclass(frozen=True)
class NumberConfig:
    """Configuration for one number type."""

    label: str
    command_template: str
    get_value: Callable[[AwolValerionDevice], str | None]
    min_value: int
    max_value: int
    step: int = 1
    display_mode: DisplayMode = DisplayMode.AUTO

    @property
    def options(self) -> dict[str, Any]:
        """Return the static UC API number options."""
        return {
            Options.MIN: self.min_value,
            Options.MAX: self.max_value,
            Options.STEP: self.step,
            Options.DECIMALS: 0,
            Options.DISPLAY_MODE: self.display_mode,
            Options.READABLE: True,
        }


NUMBER_CONFIGS: dict[NumberType, NumberConfig] = {
    NumberType.LASER_LUMINANCE: NumberConfig(
        label="Laser Luminance",
        command_template=AwolValerionCommands.SET_LASER_LUMINANCE,
        get_value=lambda device: device.status.laser_luminance,
        min_value=0,
        max_value=10,
        display_mode=DisplayMode.SLIDER,
    ),
}


def _to_int(value: Any) -> int | None:
    """Convert a numeric value to an integer, or ``None`` if it is not numeric."""
    try:
        return round(float(value))
    except TypeError, ValueError, OverflowError:
        return None


class AwolValerionNumber(Number, Entity):
    """Number Entity for AWOL Valerion projectors."""

    def __init__(
        self,
        device: AwolValerionDevice,
        number_type: NumberType,
    ) -> None:
        """Initialize the number entity."""
        self._device = device
        self._number_config = NUMBER_CONFIGS[number_type]
        identifier = create_entity_id(
            EntityTypes.NUMBER, device.identifier, number_type
        )

        _LOG.debug("Initializing number: %s", identifier)

        super().__init__(
            identifier=identifier,
            name=f"{device.name} Number: {self._number_config.label}",
            features=[NumberFeatures.VALUE],
            attributes={},
            options=self._number_config.options,
            cmd_handler=self.handle_command,
        )

        self.subscribe_to_device(device)

    async def handle_command(
        self,
        entity: Number,
        cmd_id: str,
        params: dict[str, Any] | None,
        _: Any | None = None,
    ) -> StatusCodes:
        """Handle number commands from the remote."""
        _LOG.debug(
            "[%s] Received command for number entity: %s %s",
            entity.id,
            cmd_id,
            params if params else "",
        )

        return await self._handle_number_command(cmd_id, params or {})

    def _get_value(self) -> int | None:
        return _to_int(self._number_config.get_value(self._device))

    def _get_number_attributes(self) -> dict[str, Any]:
        """Build UC API attributes from the active number config."""
        return {
            NumberAttr.STATE: _NUMBER_STATE_MAPPING[self._device.state],
            NumberAttr.VALUE: self._get_value(),
        }

    async def _handle_number_command(
        self, cmd_id: str, params: dict[str, Any]
    ) -> StatusCodes:
        match cmd_id:
            case NumberCommands.SET_VALUE:
                target = _to_int(params.get("value"))

            case NumberCommands.INCREMENT | NumberCommands.DECREMENT:
                step = _to_int(params.get("step", self._number_config.step))
                current = self._get_value()
                if step is None:
                    target = None
                elif current is None:
                    return StatusCodes.OK
                elif cmd_id == NumberCommands.INCREMENT:
                    target = current + step
                else:
                    target = current - step

            case _:
                _LOG.warning("Unhandled command: %s", cmd_id)
                return StatusCodes.NOT_IMPLEMENTED

        if target is None:
            _LOG.warning("Invalid parameters for number: %s", params)
            return StatusCodes.BAD_REQUEST

        config = self._number_config
        target = max(config.min_value, min(config.max_value, target))
        if not await self._device.send_raw(config.command_template.format(target)):
            return StatusCodes.SERVER_ERROR
        return StatusCodes.OK

    def map_entity_states(self, device_state: AwolValerionStates) -> States:
        """Convert a device-specific state to a UC API entity state."""
        return _NUMBER_STATE_MAPPING[device_state]

    async def sync_state(self) -> None:
        """Update the number attributes."""
        self.update(self._get_number_attributes())
