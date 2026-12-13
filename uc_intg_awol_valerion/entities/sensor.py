# pylint: disable=duplicate-code

"""
Sensor Entity.

:license: Mozilla Public License Version 2.0, see LICENSE for more details.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ucapi import EntityTypes, Sensor
from ucapi.sensor import Attributes as SensorAttr
from ucapi.sensor import DeviceClasses, States
from ucapi_framework import Entity, create_entity_id

from uc_intg_awol_valerion.const import (
    AwolValerionStates,
)
from uc_intg_awol_valerion.device import AwolValerionDevice

_LOG = logging.getLogger(__name__)

_SENSOR_STATE_MAPPING = {
    AwolValerionStates.ON: States.ON,
    AwolValerionStates.OFF: States.UNAVAILABLE,
    AwolValerionStates.UNAVAILABLE: States.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: States.UNKNOWN,
}


class SensorType(StrEnum):
    """Defines the supported sensor types for AWOL Valerion projectors."""

    MUTE = "mute"
    SOURCE = "source"
    VOLUME = "volume"
    INPUT_RESOLUTION = "input_resolution"
    RECOMMENDED_RESOLUTION = "recommended_resolution"
    ASPECT_RATIO = "aspect_ratio"
    COLOR_TEMPERATURE = "color_temperature"
    DYNAMIC_TONE_MAPPING = "dynamic_tone_mapping"
    EBL = "ebl"
    FAN_SPEED = "fan_speed"
    GAMMA = "gamma"
    LASER_LUMINANCE = "laser_luminance"
    MOTION_ENHANCEMENT = "motion_enhancement"
    PICTURE_MODE = "picture_mode"
    SIGNAL_INFO = "signal_info"
    TEMPERATURE = "temperature"


@dataclass(frozen=True)
class SensorConfig:
    """Configuration for one sensor type."""

    label: str
    device_class: DeviceClasses
    value_getter: Callable[[AwolValerionDevice], str | None]
    unit: str | None = None


SENSOR_CONFIGS: dict[SensorType, SensorConfig] = {
    SensorType.MUTE: SensorConfig(
        label="Mute",
        device_class=DeviceClasses.BINARY,
        value_getter=lambda device: "on" if device.status.muted else "off",
        unit="sound",
    ),
    SensorType.SOURCE: SensorConfig(
        label="Source",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: device.status.input,
    ),
    SensorType.VOLUME: SensorConfig(
        label="Volume",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.volume),
    ),
    SensorType.INPUT_RESOLUTION: SensorConfig(
        label="Input Resolution",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.input_resolution),
    ),
    SensorType.RECOMMENDED_RESOLUTION: SensorConfig(
        label="Recommended Resolution",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.identity.rec_resolution),
    ),
    SensorType.ASPECT_RATIO: SensorConfig(
        label="Aspect Ratio",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.aspect_ratio),
    ),
    SensorType.COLOR_TEMPERATURE: SensorConfig(
        label="Color Temperature",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.color_temperature),
    ),
    SensorType.DYNAMIC_TONE_MAPPING: SensorConfig(
        label="Dynamic Tone Mapping",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.dynamic_tone_mapping),
    ),
    SensorType.EBL: SensorConfig(
        label="EBL",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.ebl),
    ),
    SensorType.FAN_SPEED: SensorConfig(
        label="Fan Speed",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.fan_speed_display),
    ),
    SensorType.GAMMA: SensorConfig(
        label="Gamma",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.gamma),
    ),
    SensorType.LASER_LUMINANCE: SensorConfig(
        label="Laser Luminance",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.laser_luminance),
    ),
    SensorType.MOTION_ENHANCEMENT: SensorConfig(
        label="Motion Enhancement",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.motion_enhancement),
    ),
    SensorType.PICTURE_MODE: SensorConfig(
        label="Picture Mode",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.picture_mode),
    ),
    SensorType.SIGNAL_INFO: SensorConfig(
        label="Signal Info",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: (
            device.status.signal_info.pretty_print if device.status.signal_info else ""
        ),
    ),
    SensorType.TEMPERATURE: SensorConfig(
        label="Temperature",
        device_class=DeviceClasses.CUSTOM,
        value_getter=lambda device: str(device.status.temperature_display),
    ),
}


class AwolValerionSensor(Sensor, Entity):
    """Sensor for the AWOL Valerion projectors."""

    def __init__(self, device: AwolValerionDevice, sensor_type: SensorType) -> None:
        """Initialize the sensor entity."""
        self._device = device
        self._sensor_config = SENSOR_CONFIGS[sensor_type]
        identifier = create_entity_id(
            EntityTypes.SENSOR, device.identifier, sensor_type
        )

        _LOG.debug("Initializing sensor: %s", identifier)

        super().__init__(
            identifier=identifier,
            name=f"{device.name} Sensor: {self._sensor_config.label}",
            features=[],
            attributes={},
            device_class=self._sensor_config.device_class,
            options={},
        )

        self.subscribe_to_device(device)

    def map_entity_states(self, device_state: AwolValerionStates) -> States:
        """Convert a device-specific state to a UC API entity state."""
        return _SENSOR_STATE_MAPPING[device_state]

    async def sync_state(self) -> None:
        """Update the sensor attributes."""
        self.update(self._get_sensor_attributes())

    def _get_sensor_attributes(self) -> dict[str, Any]:
        """Build UC API attributes from the active sensor config."""
        attributes = {
            SensorAttr.STATE: _SENSOR_STATE_MAPPING[self._device.state],
            SensorAttr.VALUE: self._sensor_config.value_getter(self._device),
        }
        if self._sensor_config.unit is not None:
            attributes[SensorAttr.UNIT] = self._sensor_config.unit
        return attributes
