"""Tests for the remote entity."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from ucapi import StatusCodes
from ucapi.remote import Attributes as RemoteAttr
from ucapi.remote import Commands, Features
from ucapi.remote import States as RemoteStates

from tests.helpers import SIMPLE_COMMAND_METHODS, DeviceUnderTest, is_subscribed
from uc_intg_awol_valerion.const import AwolValerionStates, SimpleCommands
from uc_intg_awol_valerion.entities import remote as remote_module
from uc_intg_awol_valerion.entities.remote import AwolValerionRemote
from uc_intg_awol_valerion.pjlink import PJLinkStatus

STATE_MAPPING = {
    AwolValerionStates.ON: RemoteStates.ON,
    AwolValerionStates.OFF: RemoteStates.OFF,
    AwolValerionStates.UNAVAILABLE: RemoteStates.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: RemoteStates.UNKNOWN,
}


@pytest.fixture
def sleep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(remote_module.asyncio, "sleep", sleep)
    return sleep


def create_remote(projector: DeviceUnderTest) -> AwolValerionRemote:
    return AwolValerionRemote(projector.device.device_config, projector.device)


def send_command(
    projector: DeviceUnderTest, cmd_id: str, params: dict[str, Any] | None = None
) -> StatusCodes:
    remote = create_remote(projector)
    return projector.run(remote.command(cmd_id, params, websocket=None))


def test_remote_is_set_up_from_the_config(projector: DeviceUnderTest) -> None:
    remote = create_remote(projector)

    assert remote.id == "remote.valerion"
    assert remote.name == {"en": "Valerion Remote"}
    assert remote.features == [Features.ON_OFF, Features.SEND_CMD, Features.TOGGLE]
    assert remote.attributes == {}
    assert remote.options == {
        "simple_commands": [member.value for member in SimpleCommands]
    }
    assert is_subscribed(remote, projector.device)


@pytest.mark.parametrize(
    ("cmd_id", "method"),
    [
        (Commands.ON, "power_on"),
        (Commands.OFF, "power_off"),
        (Commands.TOGGLE, "power_toggle"),
        *SIMPLE_COMMAND_METHODS.items(),
    ],
)
def test_commands_call_the_device(
    projector: DeviceUnderTest, device_calls: MagicMock, cmd_id: str, method: str
) -> None:
    assert send_command(projector, cmd_id) == StatusCodes.OK
    assert device_calls.mock_calls == [getattr(call, method)()]


@pytest.mark.parametrize(("command", "method"), SIMPLE_COMMAND_METHODS.items())
def test_send_cmd_calls_simple_commands(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    sleep: AsyncMock,
    command: str,
    method: str,
) -> None:
    assert send_command(projector, Commands.SEND_CMD, {"command": command}) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [getattr(call, method)()]
    sleep.assert_awaited_once_with(0.1)


def test_send_cmd_sends_unknown_commands_raw(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    assert send_command(projector, Commands.SEND_CMD, {"command": "%1POWR 1"}) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [call.send_raw("%1POWR 1")]
    sleep.assert_awaited_once_with(0.1)


def test_send_cmd_repeats_with_a_delay(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {"command": SimpleCommands.VOLUME_UP, "repeat": 3, "delay": 250}

    assert send_command(projector, Commands.SEND_CMD, params) == StatusCodes.OK
    assert device_calls.mock_calls == [call.volume_up()] * 3
    assert sleep.await_args_list == [call(0.25)] * 3


def test_send_cmd_sleeps_for_a_delay_of_one_millisecond(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {"command": SimpleCommands.VOLUME_UP, "delay": 1}

    assert send_command(projector, Commands.SEND_CMD, params) == StatusCodes.OK
    assert device_calls.mock_calls == [call.volume_up()]
    sleep.assert_awaited_once_with(0.001)


@pytest.mark.parametrize("delay", [0, -1])
def test_send_cmd_without_delay_does_not_sleep(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock, delay: int
) -> None:
    params = {"command": SimpleCommands.VOLUME_UP, "repeat": 2, "delay": delay}

    assert send_command(projector, Commands.SEND_CMD, params) == StatusCodes.OK
    assert device_calls.mock_calls == [call.volume_up()] * 2
    sleep.assert_not_awaited()


def test_send_cmd_with_zero_repeats_does_nothing(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {"command": SimpleCommands.VOLUME_UP, "repeat": 0}

    assert send_command(projector, Commands.SEND_CMD, params) == StatusCodes.OK
    assert device_calls.mock_calls == []
    sleep.assert_not_awaited()


def test_send_cmd_sequence_sends_each_command(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {
        "sequence": [SimpleCommands.MENU, SimpleCommands.CURSOR_DOWN, "%3RCNC 4"],
        "repeat": 2,
        "delay": 0,
    }

    assert send_command(projector, Commands.SEND_CMD_SEQUENCE, params) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [
        call.menu(),
        call.menu(),
        call.cursor_down(),
        call.cursor_down(),
        call.send_raw("%3RCNC 4"),
        call.send_raw("%3RCNC 4"),
    ]
    sleep.assert_not_awaited()


def test_send_cmd_sequence_uses_the_given_delay(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {"sequence": [SimpleCommands.MENU, SimpleCommands.BACK], "delay": 250}

    assert send_command(projector, Commands.SEND_CMD_SEQUENCE, params) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [call.menu(), call.back()]
    assert sleep.await_args_list == [call(0.25)] * 2


def test_send_cmd_sequence_uses_the_default_delay(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {"sequence": [SimpleCommands.MENU, SimpleCommands.BACK]}

    assert send_command(projector, Commands.SEND_CMD_SEQUENCE, params) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [call.menu(), call.back()]
    assert sleep.await_args_list == [call(0.1)] * 2


@pytest.mark.parametrize(
    ("cmd_id", "params"),
    [
        (Commands.SEND_CMD, None),
        (Commands.SEND_CMD, {}),
        (Commands.SEND_CMD, {"command": ""}),
        (Commands.SEND_CMD_SEQUENCE, None),
        (Commands.SEND_CMD_SEQUENCE, {}),
        (Commands.SEND_CMD_SEQUENCE, {"sequence": []}),
    ],
)
def test_commands_without_required_parameters_are_rejected(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    cmd_id: str,
    params: dict[str, Any] | None,
) -> None:
    assert send_command(projector, cmd_id, params) == StatusCodes.BAD_REQUEST
    assert device_calls.mock_calls == []


@pytest.mark.parametrize("cmd_id", ["stop_send", "UNKNOWN"])
def test_unknown_commands_are_not_implemented(
    projector: DeviceUnderTest, device_calls: MagicMock, cmd_id: str
) -> None:
    assert send_command(projector, cmd_id) == StatusCodes.NOT_IMPLEMENTED
    assert device_calls.mock_calls == []


def test_invalid_parameter_types_are_a_bad_request(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    params = {"command": SimpleCommands.MENU, "repeat": "3"}

    # range("3") raises a TypeError, which is not treated as a bad request.
    assert send_command(projector, Commands.SEND_CMD, params) == (
        StatusCodes.SERVER_ERROR
    )
    assert device_calls.mock_calls == []
    sleep.assert_not_awaited()


def test_value_errors_are_a_bad_request(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    device_calls.power_on.side_effect = ValueError("invalid")

    assert send_command(projector, Commands.ON) == StatusCodes.BAD_REQUEST


def test_unexpected_errors_are_a_server_error(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    device_calls.power_on.side_effect = OSError("down")

    assert send_command(projector, Commands.ON) == StatusCodes.SERVER_ERROR


@pytest.mark.parametrize(("state", "entity_state"), STATE_MAPPING.items())
def test_device_states_are_mapped(
    projector: DeviceUnderTest, state: AwolValerionStates, entity_state: RemoteStates
) -> None:
    assert create_remote(projector).map_entity_states(state) == entity_state


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (PJLinkStatus(power=AwolValerionStates.ON, reachable=True), RemoteStates.ON),
        (PJLinkStatus(power=AwolValerionStates.OFF, reachable=True), RemoteStates.OFF),
        (PJLinkStatus(), RemoteStates.UNAVAILABLE),
    ],
)
def test_sync_state_reports_the_device_state(
    projector: DeviceUnderTest, status: PJLinkStatus, state: RemoteStates
) -> None:
    remote = create_remote(projector)
    remote.update = MagicMock()
    projector.device.status = status

    projector.run(remote.sync_state())

    remote.update.assert_called_once_with({RemoteAttr.STATE: state})


@pytest.mark.parametrize(
    ("cmd_id", "method"),
    [
        (Commands.ON, "power_on"),
        (Commands.OFF, "power_off"),
        (Commands.TOGGLE, "power_toggle"),
        (SimpleCommands.MENU, "menu"),
    ],
)
def test_failed_device_command_is_a_server_error(
    projector: DeviceUnderTest, device_calls: MagicMock, cmd_id: str, method: str
) -> None:
    getattr(device_calls, method).return_value = False

    assert send_command(projector, cmd_id) == StatusCodes.SERVER_ERROR


@pytest.mark.parametrize("command", [SimpleCommands.VOLUME_UP, "%3RCNC 4"])
def test_send_cmd_stops_repeating_after_a_failure(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    sleep: AsyncMock,
    command: str,
) -> None:
    device_calls.volume_up.return_value = False
    device_calls.send_raw.return_value = False
    params = {"command": command, "repeat": 3}

    assert send_command(projector, Commands.SEND_CMD, params) == (
        StatusCodes.SERVER_ERROR
    )
    assert len(device_calls.mock_calls) == 1
    sleep.assert_not_awaited()


def test_send_cmd_sequence_stops_at_the_first_failure(
    projector: DeviceUnderTest, device_calls: MagicMock, sleep: AsyncMock
) -> None:
    device_calls.cursor_down.return_value = False
    params = {"sequence": [SimpleCommands.MENU, SimpleCommands.CURSOR_DOWN, "%3RCNC 4"]}

    assert send_command(projector, Commands.SEND_CMD_SEQUENCE, params) == (
        StatusCodes.SERVER_ERROR
    )
    assert device_calls.mock_calls == [call.menu(), call.cursor_down()]
    assert sleep.await_args_list == [call(0.1)]
