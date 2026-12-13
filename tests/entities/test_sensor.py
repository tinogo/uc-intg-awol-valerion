"""Tests for the sensor entities."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from ucapi.sensor import Attributes as SensorAttr
from ucapi.sensor import DeviceClasses
from ucapi.sensor import States as SensorStates

from tests.helpers import DeviceUnderTest, is_subscribed
from uc_intg_awol_valerion.const import AwolValerionStates
from uc_intg_awol_valerion.entities.sensor import AwolValerionSensor, SensorType
from uc_intg_awol_valerion.pjlink import (
    EBL_LIST_VALERION,
    PJLinkIdentity,
    PJLinkStatus,
    SignalInfo,
)

STATE_MAPPING = {
    AwolValerionStates.ON: SensorStates.ON,
    AwolValerionStates.OFF: SensorStates.UNAVAILABLE,
    AwolValerionStates.UNAVAILABLE: SensorStates.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: SensorStates.UNKNOWN,
}

# The label and the values of each sensor type for a full and an empty status.
SENSORS: dict[SensorType, tuple[str, Any, Any]] = {
    SensorType.MUTE: ("Mute", "on", "off"),
    SensorType.SOURCE: ("Source", "HDMI 2", None),
    SensorType.VOLUME: ("Volume", "42", "0"),
    SensorType.INPUT_RESOLUTION: ("Input Resolution", "3840x2160", "None"),
    SensorType.RECOMMENDED_RESOLUTION: ("Recommended Resolution", "4K", ""),
    SensorType.ASPECT_RATIO: ("Aspect Ratio", "16:9", "None"),
    SensorType.COLOR_TEMPERATURE: ("Color Temperature", "Warm 2", "None"),
    SensorType.DYNAMIC_TONE_MAPPING: ("Dynamic Tone Mapping", "High", "None"),
    SensorType.EBL: ("EBL", "Medium", "None"),
    SensorType.FAN_SPEED: ("Fan Speed", "F1: 1200 RPM, F2: 1300 RPM", "None"),
    SensorType.GAMMA: ("Gamma", "2.2", "None"),
    SensorType.LASER_LUMINANCE: ("Laser Luminance", "7", "None"),
    SensorType.MOTION_ENHANCEMENT: ("Motion Enhancement", "Standard", "None"),
    SensorType.PICTURE_MODE: ("Picture Mode", "Cinema", "None"),
    SensorType.SIGNAL_INFO: ("Signal Info", "3840x2160 | HDR | BT.2020", ""),
    SensorType.TEMPERATURE: ("Temperature", "T1: 41°C, T2: 43°C", "None"),
}

FULL_STATUS = PJLinkStatus(
    power=AwolValerionStates.ON,
    reachable=True,
    input_id="32",
    input_list={"HDMI 1": "31", "HDMI 2": "32"},
    muted=True,
    volume=42,
    input_resolution="3840x2160",
    aspect_ratio_id="3",
    color_temperature_id="1",
    dynamic_tone_mapping_id="2",
    ebl_id="2",
    ebl_list=dict(EBL_LIST_VALERION),
    fan_speed="1200 1300 1400",
    gamma_id="1",
    laser_luminance="7",
    motion_enhancement_id="4",
    picture_mode="Cinema",
    signal_info=SignalInfo(hdr=True, color_space="2", resolution="3840x2160"),
    temperature="41 43 45",
)


def create_sensor(
    projector: DeviceUnderTest, sensor_type: SensorType
) -> AwolValerionSensor:
    return AwolValerionSensor(projector.device, sensor_type)


def get_attributes(
    projector: DeviceUnderTest, sensor_type: SensorType
) -> dict[str, Any]:
    sensor = create_sensor(projector, sensor_type)
    update = MagicMock()
    sensor.update = update
    projector.run(sensor.sync_state())
    update.assert_called_once()
    return update.call_args.args[0]


def test_every_sensor_type_is_tested() -> None:
    assert set(SENSORS) == set(SensorType)


@pytest.mark.parametrize("sensor_type", list(SensorType))
def test_sensor_is_set_up_from_the_type(
    projector: DeviceUnderTest, sensor_type: SensorType
) -> None:
    sensor = create_sensor(projector, sensor_type)

    assert sensor.id == f"sensor.valerion.{sensor_type}"
    assert sensor.name == {"en": f"Valerion Sensor: {SENSORS[sensor_type][0]}"}
    assert sensor.features == []
    assert sensor.attributes == {}
    assert sensor.options == {}
    expected_class = (
        DeviceClasses.BINARY if sensor_type is SensorType.MUTE else DeviceClasses.CUSTOM
    )
    assert sensor.device_class == expected_class
    assert is_subscribed(sensor, projector.device)


@pytest.mark.parametrize("sensor_type", list(SensorType))
def test_sensor_reports_the_value_of_a_full_status(
    projector: DeviceUnderTest, sensor_type: SensorType
) -> None:
    projector.device.status = FULL_STATUS
    projector.device.identity = PJLinkIdentity(rec_resolution="4K")

    attributes = get_attributes(projector, sensor_type)

    assert attributes[SensorAttr.STATE] == SensorStates.ON
    assert attributes[SensorAttr.VALUE] == SENSORS[sensor_type][1]


@pytest.mark.parametrize("sensor_type", list(SensorType))
def test_sensor_reports_the_value_of_an_empty_status(
    projector: DeviceUnderTest, sensor_type: SensorType
) -> None:
    attributes = get_attributes(projector, sensor_type)

    assert attributes[SensorAttr.STATE] == SensorStates.UNAVAILABLE
    assert attributes[SensorAttr.VALUE] == SENSORS[sensor_type][2]


@pytest.mark.parametrize("sensor_type", list(SensorType))
def test_only_the_mute_sensor_has_a_unit(
    projector: DeviceUnderTest, sensor_type: SensorType
) -> None:
    attributes = get_attributes(projector, sensor_type)

    if sensor_type is SensorType.MUTE:
        assert attributes[SensorAttr.UNIT] == "sound"
    else:
        assert SensorAttr.UNIT not in attributes
    assert len(attributes) == (3 if sensor_type is SensorType.MUTE else 2)


@pytest.mark.parametrize(("state", "entity_state"), STATE_MAPPING.items())
def test_device_states_are_mapped(
    projector: DeviceUnderTest, state: AwolValerionStates, entity_state: SensorStates
) -> None:
    sensor = create_sensor(projector, SensorType.VOLUME)

    assert sensor.map_entity_states(state) == entity_state


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (
            PJLinkStatus(power=AwolValerionStates.OFF, reachable=True),
            SensorStates.UNAVAILABLE,
        ),
        (
            PJLinkStatus(power=AwolValerionStates.UNKNOWN, reachable=True),
            SensorStates.UNKNOWN,
        ),
    ],
)
def test_sync_state_maps_the_device_state(
    projector: DeviceUnderTest, status: PJLinkStatus, state: SensorStates
) -> None:
    projector.device.status = status

    assert get_attributes(projector, SensorType.VOLUME)[SensorAttr.STATE] == state
