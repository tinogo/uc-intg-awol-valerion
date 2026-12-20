"""Tests for the select entities."""

from typing import Any
from unittest.mock import MagicMock, call

import pytest
from ucapi import StatusCodes
from ucapi.select import Attributes as SelectAttr
from ucapi.select import Commands as SelectCommands
from ucapi.select import States as SelectStates

from tests.helpers import DeviceUnderTest, is_subscribed
from uc_intg_awol_valerion.const import AwolValerionStates
from uc_intg_awol_valerion.entities.select import AwolValerionSelect, SelectType
from uc_intg_awol_valerion.pjlink import (
    EBL_LIST_VALERION,
    PJLinkIdentity,
    PJLinkStatus,
    SignalInfo,
)

STATE_MAPPING = {
    AwolValerionStates.ON: SelectStates.ON,
    AwolValerionStates.OFF: SelectStates.UNAVAILABLE,
    AwolValerionStates.UNAVAILABLE: SelectStates.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: SelectStates.UNKNOWN,
}

LASER_LUMINANCE_OPTIONS = [str(value) for value in range(11)]


class Expected:
    """The expected name, options, current option and command of a select type."""

    def __init__(
        self, label: str, options: list[str], current: str | None, command: str
    ) -> None:
        self.label = label
        self.options = options
        self.current = current
        self.command = command


SELECTS = {
    SelectType.COLOR_TEMPERATURE: Expected(
        "Color Temperature",
        ["Warm 1", "Warm 2", "Standard", "Cool"],
        "Warm 2",
        "%3CLTP {}",
    ),
    SelectType.DYNAMIC_TONE_MAPPING: Expected(
        "Dynamic Tone Mapping", ["Off", "Low", "High"], "High", "%3DYTM {}"
    ),
    SelectType.EBL: Expected(
        "EBL", ["Off", "Low", "Medium", "High"], "Medium", "%3ENBL {}"
    ),
    SelectType.GAMMA: Expected("Gamma", [], "2.2", "%3GAMA {}"),
    SelectType.LASER_LUMINANCE: Expected(
        "Laser Luminance", LASER_LUMINANCE_OPTIONS, "7", "%3LASL {}"
    ),
    SelectType.MOTION_ENHANCEMENT: Expected(
        "Motion Enhancement",
        ["Off", "Custom", "Film", "Clear", "Standard", "Smooth"],
        "Standard",
        "%3MOTN {}",
    ),
    SelectType.PICTURE_MODE: Expected(
        "Picture Mode", ["Standard", "Cinema", "Game"], "Cinema", "%3PICT {}"
    ),
}

# The device value of the last option of each select type.
LAST_OPTION_VALUES = {
    SelectType.COLOR_TEMPERATURE: "3",
    SelectType.DYNAMIC_TONE_MAPPING: "2",
    SelectType.EBL: "3",
    SelectType.LASER_LUMINANCE: "10",
    SelectType.MOTION_ENHANCEMENT: "5",
    SelectType.PICTURE_MODE: "Game",
}


@pytest.fixture(autouse=True)
def hdr_status(projector: DeviceUnderTest) -> PJLinkStatus:
    status = PJLinkStatus(
        power=AwolValerionStates.ON,
        reachable=True,
        color_temperature_id="1",
        dynamic_tone_mapping_id="2",
        ebl_id="2",
        ebl_list=dict(EBL_LIST_VALERION),
        gamma_id="1",
        laser_luminance="7",
        motion_enhancement_id="4",
        picture_mode="Cinema",
        picture_mode_list=["Standard", "Cinema", "Game"],
        signal_info=SignalInfo(hdr=True),
    )
    projector.device.status = status
    return status


def create_select(
    projector: DeviceUnderTest, select_type: SelectType
) -> AwolValerionSelect:
    return AwolValerionSelect(projector.device, select_type)


def send_command(
    projector: DeviceUnderTest,
    select_type: SelectType,
    cmd_id: str,
    params: dict[str, Any] | None = None,
) -> StatusCodes:
    select = create_select(projector, select_type)
    return projector.run(select.command(cmd_id, params, websocket=None))


def get_attributes(
    projector: DeviceUnderTest, select_type: SelectType
) -> dict[str, Any]:
    select = create_select(projector, select_type)
    update = MagicMock()
    select.update = update
    projector.run(select.sync_state())
    update.assert_called_once()
    return update.call_args.args[0]


def test_every_select_type_is_tested() -> None:
    assert set(SELECTS) == set(SelectType)


@pytest.mark.parametrize("select_type", list(SelectType))
def test_select_is_set_up_from_the_type(
    projector: DeviceUnderTest, select_type: SelectType
) -> None:
    select = create_select(projector, select_type)

    assert select.id == f"select.valerion.{select_type}"
    assert select.name == {"en": f"Valerion Select: {SELECTS[select_type].label}"}
    assert select.attributes == {}
    assert is_subscribed(select, projector.device)


@pytest.mark.parametrize("select_type", list(SelectType))
def test_sync_state_reports_options_and_current_option(
    projector: DeviceUnderTest, select_type: SelectType
) -> None:
    expected = SELECTS[select_type]

    assert get_attributes(projector, select_type) == {
        SelectAttr.STATE: SelectStates.ON,
        SelectAttr.CURRENT_OPTION: expected.current,
        SelectAttr.OPTIONS: expected.options,
    }


@pytest.mark.parametrize(
    ("select_type", "hdr", "options"),
    [
        (SelectType.DYNAMIC_TONE_MAPPING, False, []),
        (SelectType.GAMMA, False, ["2.0", "2.2", "2.4", "BT1886"]),
    ],
)
def test_options_depend_on_the_signal(
    projector: DeviceUnderTest,
    hdr_status: PJLinkStatus,
    select_type: SelectType,
    hdr: bool,
    options: list[str],
) -> None:
    hdr_status.signal_info = SignalInfo(hdr=hdr)

    assert get_attributes(projector, select_type)[SelectAttr.OPTIONS] == options


@pytest.mark.parametrize(
    ("laser_luminance", "state"),
    [
        ("0", SelectStates.UNAVAILABLE),
        ("5", SelectStates.UNAVAILABLE),
        ("6", SelectStates.ON),
        ("10", SelectStates.ON),
        (None, SelectStates.ON),
        ("ERR", SelectStates.ON),
    ],
)
def test_ebl_requires_a_laser_luminance_of_at_least_six(
    projector: DeviceUnderTest,
    hdr_status: PJLinkStatus,
    laser_luminance: str | None,
    state: SelectStates,
) -> None:
    hdr_status.laser_luminance = laser_luminance

    assert get_attributes(projector, SelectType.EBL)[SelectAttr.STATE] == state


def test_aetherion_ebl_ignores_the_laser_luminance(
    projector: DeviceUnderTest, hdr_status: PJLinkStatus
) -> None:
    projector.device.identity = PJLinkIdentity(product="AWOL Aetherion Max")
    hdr_status.laser_luminance = "0"

    assert (
        get_attributes(projector, SelectType.EBL)[SelectAttr.STATE] == SelectStates.ON
    )


def test_low_laser_luminance_keeps_other_selects_available(
    projector: DeviceUnderTest, hdr_status: PJLinkStatus
) -> None:
    hdr_status.laser_luminance = "0"

    assert (
        get_attributes(projector, SelectType.GAMMA)[SelectAttr.STATE] == SelectStates.ON
    )


def test_sync_state_of_an_unreachable_projector(projector: DeviceUnderTest) -> None:
    projector.device.status = PJLinkStatus()

    assert get_attributes(projector, SelectType.COLOR_TEMPERATURE) == {
        SelectAttr.STATE: SelectStates.UNAVAILABLE,
        SelectAttr.CURRENT_OPTION: None,
        SelectAttr.OPTIONS: ["Warm 1", "Warm 2", "Standard", "Cool"],
    }


@pytest.mark.parametrize(("select_type", "value"), LAST_OPTION_VALUES.items())
def test_select_option_sends_the_device_value(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    select_type: SelectType,
    value: str,
) -> None:
    expected = SELECTS[select_type]

    status = send_command(
        projector,
        select_type,
        SelectCommands.SELECT_OPTION,
        {"option": expected.options[-1]},
    )

    assert status == StatusCodes.OK
    assert device_calls.mock_calls == [call.send_raw(expected.command.format(value))]


@pytest.mark.parametrize(
    ("select_type", "params"),
    [
        (SelectType.COLOR_TEMPERATURE, None),
        (SelectType.COLOR_TEMPERATURE, {}),
        (SelectType.COLOR_TEMPERATURE, {"option": None}),
        (SelectType.COLOR_TEMPERATURE, {"option": "Hot"}),
        (SelectType.GAMMA, {"option": "HLG"}),
        (SelectType.LASER_LUMINANCE, {"option": "bright"}),
        (SelectType.LASER_LUMINANCE, {"option": 3}),
        (SelectType.PICTURE_MODE, {"option": "Unknown"}),
    ],
)
def test_select_option_rejects_missing_or_unknown_options(
    projector: DeviceUnderTest,
    hdr_status: PJLinkStatus,
    device_calls: MagicMock,
    select_type: SelectType,
    params: dict[str, Any] | None,
) -> None:
    hdr_status.signal_info = SignalInfo(hdr=False)

    status = send_command(projector, select_type, SelectCommands.SELECT_OPTION, params)

    assert status == StatusCodes.BAD_REQUEST
    assert device_calls.mock_calls == []


def test_unknown_commands_are_not_implemented(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    status = send_command(projector, SelectType.COLOR_TEMPERATURE, "unknown")

    assert status == StatusCodes.NOT_IMPLEMENTED
    assert device_calls.mock_calls == []


@pytest.mark.parametrize(
    ("current_id", "cmd_id", "params", "command"),
    [
        ("1", SelectCommands.SELECT_FIRST, None, "%3CLTP 0"),
        ("1", SelectCommands.SELECT_LAST, None, "%3CLTP 3"),
        ("1", SelectCommands.SELECT_NEXT, None, "%3CLTP 2"),
        ("2", SelectCommands.SELECT_NEXT, None, "%3CLTP 3"),
        ("1", SelectCommands.SELECT_PREVIOUS, None, "%3CLTP 0"),
        ("3", SelectCommands.SELECT_NEXT, None, None),
        ("3", SelectCommands.SELECT_NEXT, {"cycle": False}, None),
        ("3", SelectCommands.SELECT_NEXT, {"cycle": True}, "%3CLTP 0"),
        ("0", SelectCommands.SELECT_PREVIOUS, None, None),
        ("0", SelectCommands.SELECT_PREVIOUS, {"cycle": True}, "%3CLTP 3"),
        (None, SelectCommands.SELECT_NEXT, {"cycle": True}, None),
        (None, SelectCommands.SELECT_PREVIOUS, {"cycle": True}, None),
        (None, SelectCommands.SELECT_FIRST, None, "%3CLTP 0"),
    ],
)
def test_navigation_commands_select_the_neighbor(
    projector: DeviceUnderTest,
    hdr_status: PJLinkStatus,
    device_calls: MagicMock,
    current_id: str | None,
    cmd_id: str,
    params: dict[str, Any] | None,
    command: str | None,
) -> None:
    hdr_status.color_temperature_id = current_id

    status = send_command(projector, SelectType.COLOR_TEMPERATURE, cmd_id, params)

    assert status == StatusCodes.OK
    expected_calls = [call.send_raw(command)] if command else []
    assert device_calls.mock_calls == expected_calls


@pytest.mark.parametrize(
    "cmd_id",
    [
        SelectCommands.SELECT_FIRST,
        SelectCommands.SELECT_LAST,
        SelectCommands.SELECT_NEXT,
        SelectCommands.SELECT_PREVIOUS,
    ],
)
def test_navigation_without_options_does_nothing(
    projector: DeviceUnderTest,
    hdr_status: PJLinkStatus,
    device_calls: MagicMock,
    cmd_id: str,
) -> None:
    hdr_status.signal_info = None

    status = send_command(
        projector, SelectType.DYNAMIC_TONE_MAPPING, cmd_id, {"cycle": True}
    )

    assert status == StatusCodes.OK
    assert device_calls.mock_calls == []


def test_failed_device_command_is_a_server_error(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    device_calls.send_raw.return_value = False

    status = send_command(projector, SelectType.EBL, SelectCommands.SELECT_FIRST)

    assert status == StatusCodes.SERVER_ERROR


@pytest.mark.parametrize(("state", "entity_state"), STATE_MAPPING.items())
def test_device_states_are_mapped(
    projector: DeviceUnderTest, state: AwolValerionStates, entity_state: SelectStates
) -> None:
    select = create_select(projector, SelectType.EBL)

    assert select.map_entity_states(state) == entity_state


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (
            PJLinkStatus(power=AwolValerionStates.OFF, reachable=True),
            SelectStates.UNAVAILABLE,
        ),
        (
            PJLinkStatus(power=AwolValerionStates.UNKNOWN, reachable=True),
            SelectStates.UNKNOWN,
        ),
    ],
)
def test_sync_state_maps_the_device_state(
    projector: DeviceUnderTest, status: PJLinkStatus, state: SelectStates
) -> None:
    projector.device.status = status

    assert get_attributes(projector, SelectType.EBL)[SelectAttr.STATE] == state
