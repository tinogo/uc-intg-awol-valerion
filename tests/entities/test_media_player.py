"""Tests for the media player entity."""

from typing import Any
from unittest.mock import MagicMock, call

import pytest
from ucapi import StatusCodes
from ucapi.media_player import Attributes as MediaAttr
from ucapi.media_player import Commands, DeviceClasses, Features, Options
from ucapi.media_player import States as MediaPlayerStates

from tests.helpers import SIMPLE_COMMAND_METHODS, DeviceUnderTest, is_subscribed
from uc_intg_awol_valerion.const import AwolValerionStates, SimpleCommands
from uc_intg_awol_valerion.entities.media_player import AwolValerionMediaPlayer
from uc_intg_awol_valerion.pjlink import PJLinkStatus

COMMAND_METHODS = {
    Commands.ON: "power_on",
    Commands.OFF: "power_off",
    Commands.TOGGLE: "power_toggle",
    Commands.VOLUME_UP: "volume_up",
    Commands.VOLUME_DOWN: "volume_down",
    Commands.MUTE: "mute_on",
    Commands.UNMUTE: "mute_off",
    Commands.MUTE_TOGGLE: "mute_toggle",
    Commands.CURSOR_UP: "cursor_up",
    Commands.CURSOR_DOWN: "cursor_down",
    Commands.CURSOR_LEFT: "cursor_left",
    Commands.CURSOR_RIGHT: "cursor_right",
    Commands.CURSOR_ENTER: "cursor_enter",
    Commands.BACK: "back",
    Commands.HOME: "home",
}

STATE_MAPPING = {
    AwolValerionStates.ON: MediaPlayerStates.ON,
    AwolValerionStates.OFF: MediaPlayerStates.OFF,
    AwolValerionStates.UNAVAILABLE: MediaPlayerStates.UNAVAILABLE,
    AwolValerionStates.UNKNOWN: MediaPlayerStates.UNKNOWN,
}


def create_media_player(projector: DeviceUnderTest) -> AwolValerionMediaPlayer:
    return AwolValerionMediaPlayer(projector.device.device_config, projector.device)


def send_command(
    projector: DeviceUnderTest, cmd_id: str, params: dict[str, Any] | None = None
) -> StatusCodes:
    media_player = create_media_player(projector)
    return projector.run(media_player.command(cmd_id, params, websocket=None))


def test_media_player_is_set_up_from_the_config(projector: DeviceUnderTest) -> None:
    media_player = create_media_player(projector)

    assert media_player.id == "media_player.valerion"
    assert media_player.name == {"en": "Valerion Media Player"}
    assert media_player.features == [
        Features.ON_OFF,
        Features.DPAD,
        Features.TOGGLE,
        Features.VOLUME,
        Features.VOLUME_UP_DOWN,
        Features.HOME,
        Features.MUTE,
        Features.UNMUTE,
        Features.MUTE_TOGGLE,
        Features.SELECT_SOURCE,
    ]
    assert media_player.attributes == {}
    assert media_player.device_class == DeviceClasses.TV
    assert media_player.options == {
        Options.SIMPLE_COMMANDS: [member.value for member in SimpleCommands]
    }


def test_media_player_subscribes_to_the_device(projector: DeviceUnderTest) -> None:
    assert is_subscribed(create_media_player(projector), projector.device)


@pytest.mark.parametrize(("cmd_id", "method"), COMMAND_METHODS.items())
def test_commands_call_the_device(
    projector: DeviceUnderTest, device_calls: MagicMock, cmd_id: str, method: str
) -> None:
    assert send_command(projector, cmd_id) == StatusCodes.OK
    assert device_calls.mock_calls == [getattr(call, method)()]


@pytest.mark.parametrize(("cmd_id", "method"), SIMPLE_COMMAND_METHODS.items())
def test_simple_commands_call_the_device(
    projector: DeviceUnderTest, device_calls: MagicMock, cmd_id: str, method: str
) -> None:
    assert send_command(projector, cmd_id) == StatusCodes.OK
    assert device_calls.mock_calls == [getattr(call, method)()]


@pytest.mark.parametrize("volume", [0, 42, 100])
def test_volume_command_sets_the_volume(
    projector: DeviceUnderTest, device_calls: MagicMock, volume: int
) -> None:
    assert send_command(projector, Commands.VOLUME, {"volume": volume}) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [call.volume_x(volume)]


def test_select_source_command_selects_the_source(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    projector.device.status.input_list = {"HDMI 1": "31"}

    assert send_command(projector, Commands.SELECT_SOURCE, {"source": "HDMI 1"}) == (
        StatusCodes.OK
    )
    assert device_calls.mock_calls == [call.select_source("HDMI 1")]


@pytest.mark.parametrize(
    ("cmd_id", "params"),
    [
        (Commands.VOLUME, None),
        (Commands.VOLUME, {}),
        (Commands.VOLUME, {"volume": None}),
        (Commands.SELECT_SOURCE, None),
        (Commands.SELECT_SOURCE, {}),
        (Commands.SELECT_SOURCE, {"source": ""}),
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


@pytest.mark.parametrize("cmd_id", [Commands.PLAY_PAUSE, "UNKNOWN"])
def test_unknown_commands_are_not_implemented(
    projector: DeviceUnderTest, device_calls: MagicMock, cmd_id: str
) -> None:
    assert send_command(projector, cmd_id) == StatusCodes.NOT_IMPLEMENTED
    assert device_calls.mock_calls == []


def test_unknown_source_is_a_bad_request(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    projector.device.status.input_list = {"HDMI 1": "31"}

    assert send_command(projector, Commands.SELECT_SOURCE, {"source": "HDMI 2"}) == (
        StatusCodes.BAD_REQUEST
    )
    assert device_calls.mock_calls == []


@pytest.mark.parametrize(
    ("cmd_id", "params", "method"),
    [
        (Commands.ON, None, "power_on"),
        (Commands.MUTE_TOGGLE, None, "mute_toggle"),
        (Commands.VOLUME, {"volume": 42}, "volume_x"),
        (Commands.SELECT_SOURCE, {"source": "HDMI 1"}, "select_source"),
    ],
)
def test_failed_device_command_is_a_server_error(
    projector: DeviceUnderTest,
    device_calls: MagicMock,
    cmd_id: str,
    params: dict[str, Any] | None,
    method: str,
) -> None:
    projector.device.status.input_list = {"HDMI 1": "31"}
    getattr(device_calls, method).return_value = False

    assert send_command(projector, cmd_id, params) == StatusCodes.SERVER_ERROR


def test_invalid_values_are_a_bad_request(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    device_calls.volume_x.side_effect = ValueError("invalid literal")

    assert send_command(projector, Commands.VOLUME, {"volume": "loud"}) == (
        StatusCodes.BAD_REQUEST
    )


def test_unexpected_errors_are_a_server_error(
    projector: DeviceUnderTest, device_calls: MagicMock
) -> None:
    device_calls.power_on.side_effect = OSError("down")

    assert send_command(projector, Commands.ON) == StatusCodes.SERVER_ERROR


@pytest.mark.parametrize(("state", "entity_state"), STATE_MAPPING.items())
def test_device_states_are_mapped(
    projector: DeviceUnderTest,
    state: AwolValerionStates,
    entity_state: MediaPlayerStates,
) -> None:
    assert create_media_player(projector).map_entity_states(state) == entity_state


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (
            PJLinkStatus(power=AwolValerionStates.ON, reachable=True),
            MediaPlayerStates.ON,
        ),
        (
            PJLinkStatus(power=AwolValerionStates.OFF, reachable=True),
            MediaPlayerStates.OFF,
        ),
        (PJLinkStatus(), MediaPlayerStates.UNAVAILABLE),
    ],
)
def test_sync_state_reports_the_device_state(
    projector: DeviceUnderTest, status: PJLinkStatus, state: MediaPlayerStates
) -> None:
    media_player = create_media_player(projector)
    media_player.update = MagicMock()
    status.input_list = {"HDMI 1": "31", "HDMI 2": "32"}
    status.input_id = "32"
    status.volume = 42
    status.muted = True
    projector.device.status = status

    projector.run(media_player.sync_state())

    media_player.update.assert_called_once_with(
        {
            MediaAttr.STATE: state,
            MediaAttr.SOURCE: "HDMI 2",
            MediaAttr.SOURCE_LIST: ["HDMI 1", "HDMI 2"],
            MediaAttr.VOLUME: 42,
            MediaAttr.MUTED: True,
        }
    )
