"""Tests for the device: polling, state and commands."""

import asyncio
from unittest.mock import MagicMock

import pytest

from tests.helpers import DeviceUnderTest
from uc_intg_awol_valerion import device as device_module
from uc_intg_awol_valerion.config import AwolValerionConfig
from uc_intg_awol_valerion.const import AwolValerionCommands, AwolValerionStates
from uc_intg_awol_valerion.pjlink import (
    PJLinkAuthError,
    PJLinkError,
    PJLinkIdentity,
    PJLinkStatus,
)

ON = PJLinkStatus(power=AwolValerionStates.ON, reachable=True, volume=42)
OFF = PJLinkStatus(power=AwolValerionStates.OFF, reachable=True)
UNREACHABLE = PJLinkStatus()

# The raw PJLink command that each device command sends.
RAW_COMMANDS = {
    "cursor_up": AwolValerionCommands.SET_CURSOR_UP,
    "cursor_down": AwolValerionCommands.SET_CURSOR_DOWN,
    "cursor_left": AwolValerionCommands.SET_CURSOR_LEFT,
    "cursor_right": AwolValerionCommands.SET_CURSOR_RIGHT,
    "cursor_enter": AwolValerionCommands.SET_CURSOR_OK,
    "back": AwolValerionCommands.SET_RETURN,
    "home": AwolValerionCommands.SET_HOME,
    "menu": AwolValerionCommands.SET_MENU,
    "settings": AwolValerionCommands.SET_SETTINGS,
    "volume_up": AwolValerionCommands.SET_VOLUME_UP,
    "volume_down": AwolValerionCommands.SET_VOLUME_DOWN,
}


def test_device_exposes_its_configuration(projector: DeviceUnderTest) -> None:
    device = projector.device

    assert device.identifier == "valerion"
    assert device.name == "Valerion"
    assert device.address == "127.0.0.1"
    assert device.log_id == "Valerion"
    assert device._poll_interval == 5


def test_device_creates_the_client_from_its_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_class = MagicMock()
    monkeypatch.setattr(device_module, "PJLinkClient", client_class)
    config = AwolValerionConfig(
        identifier="valerion",
        name="Valerion",
        address="192.168.1.20",
        port=4353,
        password="secret",
    )
    loop = asyncio.new_event_loop()

    try:
        device = device_module.AwolValerionDevice(config, loop=loop)
    finally:
        loop.close()

    client_class.assert_called_once_with("192.168.1.20", 4353, "secret")
    assert device._client is client_class.return_value


def test_device_passes_its_collaborators_to_the_framework() -> None:
    config = AwolValerionConfig(
        identifier="valerion", name="Valerion", address="127.0.0.1", port=4352
    )
    config_manager = MagicMock()
    driver = MagicMock()
    loop = asyncio.new_event_loop()

    try:
        device = device_module.AwolValerionDevice(
            config, loop=loop, config_manager=config_manager, driver=driver
        )
    finally:
        loop.close()

    assert device._config_manager is config_manager
    assert device.driver is driver


def test_log_id_falls_back_to_the_identifier(projector: DeviceUnderTest) -> None:
    projector.device._device_config.name = ""

    assert projector.device.log_id == "valerion"


def test_new_device_is_unavailable(projector: DeviceUnderTest) -> None:
    assert projector.device.state is AwolValerionStates.UNAVAILABLE
    assert projector.device.power is False
    assert projector.device.status == PJLinkStatus()
    assert projector.device.identity == PJLinkIdentity()


@pytest.mark.parametrize(
    ("status", "state", "power"),
    [
        (ON, AwolValerionStates.ON, True),
        (OFF, AwolValerionStates.OFF, False),
        (UNREACHABLE, AwolValerionStates.UNAVAILABLE, False),
        (
            PJLinkStatus(power=AwolValerionStates.ON, reachable=False),
            AwolValerionStates.UNAVAILABLE,
            True,
        ),
        (
            PJLinkStatus(power=AwolValerionStates.UNKNOWN, reachable=True),
            AwolValerionStates.UNKNOWN,
            False,
        ),
    ],
)
def test_state_follows_the_status(
    projector: DeviceUnderTest,
    status: PJLinkStatus,
    state: AwolValerionStates,
    power: bool,
) -> None:
    projector.device.status = status

    assert projector.device.state is state
    assert projector.device.power is power


def test_poll_loads_the_identity_once_and_refreshes_the_status(
    projector: DeviceUnderTest,
) -> None:
    identity = PJLinkIdentity(product="Valerion")
    projector.client.get_identity.return_value = identity
    projector.client.poll.return_value = ON

    projector.run(projector.device.poll_device())
    projector.run(projector.device.poll_device())

    projector.client.get_identity.assert_awaited_once_with()
    assert projector.client.poll.await_count == 2
    assert projector.device.identity is identity
    assert projector.device.status is ON
    assert projector.push_update.call_count == 2


@pytest.mark.parametrize("error", [PJLinkAuthError("denied"), OSError("down")])
def test_poll_retries_loading_the_identity_after_a_failure(
    projector: DeviceUnderTest, error: Exception
) -> None:
    identity = PJLinkIdentity(product="Valerion")
    projector.client.get_identity.side_effect = [error, identity]
    projector.client.poll.return_value = ON

    projector.run(projector.device.poll_device())

    assert projector.device.identity == PJLinkIdentity()
    assert projector.device.status is ON

    projector.run(projector.device.poll_device())

    assert projector.device.identity is identity
    assert projector.client.get_identity.await_count == 2


def test_establish_connection_does_not_push_an_update(
    projector: DeviceUnderTest,
) -> None:
    projector.client.poll.return_value = ON

    assert projector.run(projector.device.establish_connection()) is None

    projector.client.get_identity.assert_awaited_once_with()
    assert projector.device.status is ON
    projector.push_update.assert_not_called()


def test_establish_connection_only_loads_a_missing_identity(
    projector: DeviceUnderTest,
) -> None:
    projector.client.poll.return_value = ON
    projector.run(projector.device.poll_device())

    projector.run(projector.device.establish_connection())

    projector.client.get_identity.assert_awaited_once_with()
    assert projector.client.poll.await_count == 2


@pytest.mark.parametrize(
    "failure", [UNREACHABLE, PJLinkAuthError("denied"), OSError("down"), ValueError()]
)
def test_status_is_kept_for_two_failed_polls(
    projector: DeviceUnderTest, failure: PJLinkStatus | Exception
) -> None:
    projector.client.poll.return_value = ON
    projector.run(projector.device.poll_device())
    if isinstance(failure, Exception):
        projector.client.poll.side_effect = failure
    else:
        projector.client.poll.return_value = failure

    projector.run(projector.device.poll_device())
    projector.run(projector.device.poll_device())

    assert projector.device.status is ON
    assert projector.device.state is AwolValerionStates.ON

    projector.run(projector.device.poll_device())

    assert projector.device.status == UNREACHABLE
    assert projector.device.state is AwolValerionStates.UNAVAILABLE


def test_new_device_keeps_its_status_for_two_failed_polls(
    projector: DeviceUnderTest,
) -> None:
    projector.device.status = ON
    projector.client.poll.return_value = UNREACHABLE

    projector.run(projector.device.poll_device())
    projector.run(projector.device.poll_device())

    assert projector.device.status is ON


def test_successful_poll_resets_the_failure_count(projector: DeviceUnderTest) -> None:
    projector.client.poll.side_effect = [
        ON,
        UNREACHABLE,
        UNREACHABLE,
        OFF,
        UNREACHABLE,
        UNREACHABLE,
    ]

    for _ in range(6):
        projector.run(projector.device.poll_device())

    assert projector.device.status is OFF


@pytest.mark.parametrize(
    ("method", "client_method", "current_power"),
    [
        ("power_on", "power_on", AwolValerionStates.OFF),
        ("power_on", "power_on", AwolValerionStates.UNAVAILABLE),
        ("power_off", "power_off", AwolValerionStates.ON),
        ("power_off", "power_off", AwolValerionStates.UNAVAILABLE),
    ],
)
def test_power_commands_are_sent_and_the_state_refreshed(
    projector: DeviceUnderTest,
    method: str,
    client_method: str,
    current_power: AwolValerionStates,
) -> None:
    projector.client.get_power.return_value = current_power
    projector.client.poll.return_value = ON

    assert projector.run(getattr(projector.device, method)()) is True

    getattr(projector.client, client_method).assert_awaited_once_with()
    projector.client.poll.assert_awaited_once_with()
    projector.push_update.assert_called_once_with()


@pytest.mark.parametrize(
    ("method", "current_power"),
    [("power_on", AwolValerionStates.ON), ("power_off", AwolValerionStates.OFF)],
)
def test_power_commands_are_skipped_in_the_target_state(
    projector: DeviceUnderTest, method: str, current_power: AwolValerionStates
) -> None:
    projector.client.get_power.return_value = current_power

    assert projector.run(getattr(projector.device, method)()) is True

    getattr(projector.client, method).assert_not_awaited()
    projector.client.poll.assert_not_awaited()
    projector.push_update.assert_not_called()


@pytest.mark.parametrize("method", ["power_on", "power_off"])
def test_failed_power_commands_return_false(
    projector: DeviceUnderTest, method: str
) -> None:
    projector.client.get_power.return_value = AwolValerionStates.UNAVAILABLE
    getattr(projector.client, method).side_effect = OSError("down")

    assert projector.run(getattr(projector.device, method)()) is False

    projector.push_update.assert_not_called()


@pytest.mark.parametrize("method", ["power_on", "power_off"])
def test_power_commands_fail_when_the_power_query_fails(
    projector: DeviceUnderTest, method: str
) -> None:
    projector.client.get_power.side_effect = OSError("down")

    assert projector.run(getattr(projector.device, method)()) is False
    projector.client.power_on.assert_not_awaited()
    projector.client.power_off.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "client_method"),
    [(ON, "power_off"), (OFF, "power_on"), (UNREACHABLE, "power_on")],
)
def test_power_toggle_depends_on_the_last_known_state(
    projector: DeviceUnderTest, status: PJLinkStatus, client_method: str
) -> None:
    projector.device.status = status
    projector.client.get_power.return_value = AwolValerionStates.UNAVAILABLE
    projector.client.poll.return_value = status

    assert projector.run(projector.device.power_toggle()) is True

    getattr(projector.client, client_method).assert_awaited_once_with()


def test_select_source_selects_the_input_code(projector: DeviceUnderTest) -> None:
    projector.device.status = PJLinkStatus(input_list={"HDMI 1": "31", "HDMI 2": "32"})
    projector.client.poll.return_value = ON

    assert projector.run(projector.device.select_source("HDMI 2")) is True

    projector.client.select_input.assert_awaited_once_with("32")
    projector.push_update.assert_called_once_with()


def test_select_source_ignores_unknown_sources(projector: DeviceUnderTest) -> None:
    projector.device.status = PJLinkStatus(input_list={"HDMI 1": "31"})

    assert projector.run(projector.device.select_source("HDMI 9")) is False

    projector.client.select_input.assert_not_awaited()


def test_failed_select_source_returns_false(projector: DeviceUnderTest) -> None:
    projector.device.status = PJLinkStatus(input_list={"HDMI 1": "31"})
    projector.client.select_input.side_effect = OSError("down")

    assert projector.run(projector.device.select_source("HDMI 1")) is False

    projector.push_update.assert_not_called()


@pytest.mark.parametrize(
    ("method", "muted", "expected"),
    [
        ("mute_on", False, True),
        ("mute_on", True, True),
        ("mute_off", True, False),
        ("mute_off", False, False),
        ("mute_toggle", False, True),
        ("mute_toggle", True, False),
    ],
)
def test_mute_commands_set_the_mute_state(
    projector: DeviceUnderTest, method: str, muted: bool, expected: bool
) -> None:
    projector.device.status = PJLinkStatus(muted=muted)
    projector.client.poll.return_value = ON

    assert projector.run(getattr(projector.device, method)()) is True

    projector.client.set_mute.assert_awaited_once_with(expected)
    projector.push_update.assert_called_once_with()


def test_failed_mute_command_returns_false(projector: DeviceUnderTest) -> None:
    projector.client.set_mute.side_effect = OSError("down")

    assert projector.run(projector.device.mute_on()) is False


@pytest.mark.parametrize(("method", "command"), RAW_COMMANDS.items())
def test_raw_commands_are_sent_and_the_state_refreshed(
    projector: DeviceUnderTest, method: str, command: str
) -> None:
    projector.client.poll.return_value = ON

    assert projector.run(getattr(projector.device, method)()) is True

    projector.client.send_raw.assert_awaited_once_with(command)
    projector.push_update.assert_called_once_with()


@pytest.mark.parametrize(
    ("volume", "command"),
    [
        (0, "%3VOLM 0"),
        (42, "%3VOLM 42"),
        (100, "%3VOLM 100"),
        (-5, "%3VOLM 0"),
        (150, "%3VOLM 100"),
        (42.9, "%3VOLM 42"),
        ("42", "%3VOLM 42"),
    ],
)
def test_volume_is_clamped_and_sent(
    projector: DeviceUnderTest, volume: int, command: str
) -> None:
    assert projector.run(projector.device.volume_x(volume)) is True

    projector.client.send_raw.assert_awaited_once_with(command)


def test_volume_raises_for_non_numeric_values(projector: DeviceUnderTest) -> None:
    with pytest.raises(ValueError, match="invalid literal"):
        projector.run(projector.device.volume_x("loud"))  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize(
    "error", [OSError("down"), PJLinkError("Projector rejected '%3RCNC 4'")]
)
def test_failed_raw_command_returns_false(
    projector: DeviceUnderTest, error: Exception
) -> None:
    projector.client.send_raw.side_effect = error

    assert projector.run(projector.device.send_raw("%3RCNC 4")) is False

    projector.push_update.assert_not_called()
