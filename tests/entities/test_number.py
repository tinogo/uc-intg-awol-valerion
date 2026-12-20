"""Tests for the number entities."""

from typing import Any
from unittest.mock import MagicMock, call

import pytest
from ucapi import StatusCodes
from ucapi.number import Attributes as NumberAttr
from ucapi.number import Commands as NumberCommands
from ucapi.number import DisplayMode, Options
from ucapi.number import Features as NumberFeatures
from ucapi.number import States as NumberStates

from tests.helpers import DeviceUnderTest, is_subscribed
from uc_intg_awol_valerion.const import AwolValerionStates
from uc_intg_awol_valerion.entities.number import AwolValerionNumber, NumberType
from uc_intg_awol_valerion.pjlink import PJLinkStatus

STATE_MAPPING = {
    AwolValerionStates.ON: NumberStates.ON,
    AwolValerionStates.OFF: NumberStates.UNAVAILABLE,
    AwolValerionStates.UNAVAILABLE: NumberStates.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: NumberStates.UNKNOWN,
}


@pytest.fixture(autouse=True)
def status(projector: DeviceUnderTest) -> PJLinkStatus:
    status = PJLinkStatus(
        power=AwolValerionStates.ON, reachable=True, laser_luminance="7"
    )
    projector.device.status = status
    return status


def create_number(projector: DeviceUnderTest) -> AwolValerionNumber:
    return AwolValerionNumber(projector.device, NumberType.LASER_LUMINANCE)


def send_command(
    projector: DeviceUnderTest, cmd_id: str, params: dict[str, Any] | None = None
) -> StatusCodes:
    number = create_number(projector)
    return projector.run(number.command(cmd_id, params, websocket=None))


def get_attributes(projector: DeviceUnderTest) -> dict[str, Any]:
    number = create_number(projector)
    update = MagicMock()
    number.update = update
    projector.run(number.sync_state())
    update.assert_called_once()
    return update.call_args.args[0]


def test_number_is_set_up_from_the_type(projector: DeviceUnderTest) -> None:
    number = create_number(projector)

    assert number.id == "number.valerion.laser_luminance"
    assert number.name == {"en": "Valerion Number: Laser Luminance"}
    assert number.features == [NumberFeatures.VALUE]
    assert number.attributes == {}
    assert number.options == {
        Options.MIN: 0,
        Options.MAX: 10,
        Options.STEP: 1,
        Options.DECIMALS: 0,
        Options.DISPLAY_MODE: DisplayMode.SLIDER,
        Options.READABLE: True,
    }
    assert is_subscribed(number, projector.device)


@pytest.mark.parametrize(
    ("laser_luminance", "value"), [("7", 7), (None, None), ("n/a", None)]
)
def test_sync_state_reports_the_value(
    projector: DeviceUnderTest,
    status: PJLinkStatus,
    laser_luminance: str | None,
    value: int | None,
) -> None:
    status.laser_luminance = laser_luminance

    assert get_attributes(projector) == {
        NumberAttr.STATE: NumberStates.ON,
        NumberAttr.VALUE: value,
    }


@pytest.mark.parametrize(
    ("cmd_id", "params", "command"),
    [
        (NumberCommands.SET_VALUE, {"value": 3}, "%3LASL 3"),
        (NumberCommands.SET_VALUE, {"value": 4.6}, "%3LASL 5"),
        (NumberCommands.SET_VALUE, {"value": "2"}, "%3LASL 2"),
        (NumberCommands.SET_VALUE, {"value": 42}, "%3LASL 10"),
        (NumberCommands.SET_VALUE, {"value": -1}, "%3LASL 0"),
        (NumberCommands.INCREMENT, None, "%3LASL 8"),
        (NumberCommands.INCREMENT, {"step": 2}, "%3LASL 9"),
        (NumberCommands.INCREMENT, {"step": 5}, "%3LASL 10"),
        (NumberCommands.DECREMENT, None, "%3LASL 6"),
        (NumberCommands.DECREMENT, {"step": 3}, "%3LASL 4"),
        (NumberCommands.DECREMENT, {"step": 9}, "%3LASL 0"),
    ],
)
def test_commands_send_the_clamped_value(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    cmd_id: str,
    params: dict[str, Any] | None,
    command: str,
) -> None:
    assert send_command(projector, cmd_id, params) == StatusCodes.OK
    assert device_calls.mock_calls == [call.send_raw(command)]


@pytest.mark.parametrize(
    ("cmd_id", "params"),
    [
        (NumberCommands.SET_VALUE, None),
        (NumberCommands.SET_VALUE, {"value": None}),
        (NumberCommands.SET_VALUE, {"value": "bright"}),
        (NumberCommands.SET_VALUE, {"value": float("inf")}),
        (NumberCommands.INCREMENT, {"step": "x"}),
        (NumberCommands.DECREMENT, {"step": None}),
    ],
)
def test_invalid_parameters_are_rejected(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    cmd_id: str,
    params: dict[str, Any] | None,
) -> None:
    assert send_command(projector, cmd_id, params) == StatusCodes.BAD_REQUEST
    assert device_calls.mock_calls == []


@pytest.mark.parametrize("cmd_id", [NumberCommands.INCREMENT, NumberCommands.DECREMENT])
def test_stepping_an_unknown_value_does_nothing(
    projector: DeviceUnderTest,
    status: PJLinkStatus,
    device_calls: MagicMock,
    cmd_id: str,
) -> None:
    status.laser_luminance = None

    assert send_command(projector, cmd_id) == StatusCodes.OK
    assert device_calls.mock_calls == []


def test_unknown_commands_are_not_implemented(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    assert send_command(projector, "unknown") == StatusCodes.NOT_IMPLEMENTED
    assert device_calls.mock_calls == []


def test_failed_device_command_is_a_server_error(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    device_calls.send_raw.return_value = False

    status = send_command(projector, NumberCommands.SET_VALUE, {"value": 1})

    assert status == StatusCodes.SERVER_ERROR


@pytest.mark.parametrize(("state", "entity_state"), STATE_MAPPING.items())
def test_device_states_are_mapped(
    projector: DeviceUnderTest, state: AwolValerionStates, entity_state: NumberStates
) -> None:
    assert create_number(projector).map_entity_states(state) == entity_state


def test_sync_state_of_an_unreachable_projector(projector: DeviceUnderTest) -> None:
    projector.device.status = PJLinkStatus()

    assert get_attributes(projector) == {
        NumberAttr.STATE: NumberStates.UNAVAILABLE,
        NumberAttr.VALUE: None,
    }
