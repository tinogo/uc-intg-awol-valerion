"""Tests for the PJLink client, run against a fake projector."""

import asyncio
import hashlib
import logging
import socket
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.helpers import FakeProjector
from uc_intg_awol_valerion import pjlink
from uc_intg_awol_valerion.const import AwolValerionStates
from uc_intg_awol_valerion.pjlink import (
    PJLinkAuthError,
    PJLinkClient,
    PJLinkError,
    PJLinkIdentity,
    PJLinkStatus,
    SignalInfo,
)

IDENTITY_RESPONSES = {
    "%1NAME ?": "%1NAME=Living Room",
    "%1INF1 ?": "%1INF1=AWOL Vision",
    "%1INF2 ?": "%1INF2=Valerion VisionMaster Max",
    "%1INFO ?": "%1INFO=Firmware 1.2",
    "%2SVER ?": "%2SVER=V1.0.17",
    "%2RRES ?": "%2RRES=3840x2160",
    "%1INST ?": "%1INST=31 32 33 30",
}

ON_RESPONSES = {
    "%1POWR ?": "%1POWR=1",
    "%1INPT ?": "%1INPT=32",
    "%1AVMT ?": "%1AVMT=21",
    "%3VOLM ?": "%3VOLM=42",
    "%2IRES ?": "%2IRES=3840x2160",
    "%3ASPR ?": "%3ASPR=3",
    "%3CLTP ?": "%3CLTP=1",
    "%3DYTM ?": "%3DYTM=2",
    "%3ENBL ?": "%3ENBL=2",
    "%3FANS ?": "%3FANS=1200 1300 1400",
    "%3GAMA ?": "%3GAMA=3",
    "%3LASL ?": "%3LASL=7",
    "%3MOTN ?": "%3MOTN=4",
    "%3PICT ?": "%3PICT=Cinema",
    "%3SINF ?": "%3SINF=3840x2160 2 10 0 1 60",
    "%3TEMP ?": "%3TEMP=41 43 45",
    "%3PICL ?": "%3PICL=Standard,Cinema,Game",
}

ON_POLL_COMMANDS = [
    "%1POWR ?",
    "%1INPT ?",
    "%1AVMT ?",
    "%3VOLM ?",
    "%2IRES ?",
    "%3ASPR ?",
    "%3CLTP ?",
    "%3DYTM ?",
    "%3ENBL ?",
    "%3FANS ?",
    "%3GAMA ?",
    "%3LASL ?",
    "%3MOTN ?",
    "%3PICT ?",
    "%3SINF ?",
    "%3TEMP ?",
    "%3PICL ?",
]


# Fails a test that hangs, e.g. because the client lost its timeout or left a
# connection open that the fake projector waits for. Far above _TIMEOUT below.
_HANG_GUARD = 2.0


def run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Run the coroutine, failing if it hangs or leaves a connection open."""
    writers: list[asyncio.StreamWriter] = []
    open_connection = asyncio.open_connection

    async def tracked_open_connection(
        *args: Any, **kwargs: Any
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        reader, writer = await open_connection(*args, **kwargs)
        writers.append(writer)
        return reader, writer

    async def guarded() -> T:
        guard = asyncio.timeout(_HANG_GUARD)
        try:
            async with guard:
                return await coroutine
        except TimeoutError:
            if guard.expired():
                pytest.fail("The PJLink client hung", pytrace=False)
            raise
        finally:
            # Close leaked connections while the loop runs; otherwise they only
            # raise a ResourceWarning when garbage-collected after the test.
            leaked = [writer for writer in writers if not writer.is_closing()]
            for writer in leaked:
                writer.close()
            await asyncio.sleep(0)
            if leaked:
                pytest.fail("The PJLink client left a connection open", pytrace=False)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(asyncio, "open_connection", tracked_open_connection)
        return asyncio.run(guarded())


def run_with[T](
    projector: FakeProjector,
    scenario: Callable[[PJLinkClient], Awaitable[T]],
    password: str = "",
) -> T:
    """Run a scenario with a client that talks to the given fake projector."""

    async def main() -> T:
        async with projector:
            client = PJLinkClient("127.0.0.1", projector.port, password)
            return await scenario(client)

    return run(main())


def unused_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(autouse=True)
def short_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pjlink, "_TIMEOUT", 0.5)


@pytest.mark.parametrize(
    ("response", "value"),
    [
        ("%1POWR=1", "1"),
        ("%1NAME= Living Room ", "Living Room"),
        ("%1INFO=a=b", "a=b"),
        ("%1POWR=", ""),
        ("PJLINK 0", None),
        ("", None),
    ],
)
def test_value_is_extracted_from_the_reply(response: str, value: str | None) -> None:
    assert PJLinkClient._value(response) == value


@pytest.mark.parametrize(
    ("value", "is_err"),
    [
        (None, True),
        ("ERR1", True),
        ("err3", True),
        ("ERRA", True),
        ("1", False),
        ("", False),
        ("OK", False),
    ],
)
def test_error_values_are_detected(value: str | None, is_err: bool) -> None:
    assert PJLinkClient._is_err(value) is is_err


def test_host_is_exposed() -> None:
    assert PJLinkClient("projector.local", 4352).host == "projector.local"


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        ("%1POWR=0", AwolValerionStates.OFF),
        ("%1POWR=1", AwolValerionStates.ON),
        ("%1POWR=2", AwolValerionStates.OFF),
        ("%1POWR=3", AwolValerionStates.UNAVAILABLE),
        ("%1POWR=ERR3", AwolValerionStates.UNAVAILABLE),
        ("garbage", AwolValerionStates.UNAVAILABLE),
    ],
)
def test_get_power_maps_the_reply(reply: str, state: AwolValerionStates) -> None:
    projector = FakeProjector({"%1POWR ?": reply})

    assert run_with(projector, lambda client: client.get_power()) is state
    assert projector.received == ["%1POWR ?"]


@pytest.mark.parametrize(
    ("reply", "reachable"),
    [("%1POWR=0", True), ("%1POWR=9", True), ("%1POWR=ERR3", False)],
)
def test_reachability_is_checked_with_a_power_query(
    reply: str, reachable: bool
) -> None:
    projector = FakeProjector({"%1POWR ?": reply})

    assert run_with(projector, lambda client: client.is_reachable()) is reachable


def test_each_command_uses_its_own_connection() -> None:
    projector = FakeProjector({"%1POWR ?": "%1POWR=1"})

    async def scenario(client: PJLinkClient) -> None:
        await client.get_power()
        await client.get_power()

    run_with(projector, scenario)

    assert projector.connections == 2


@pytest.mark.parametrize(
    ("method", "args", "command"),
    [
        ("power_on", (), "%1POWR 1"),
        ("power_off", (), "%1POWR 0"),
        ("select_input", ("32",), "%1INPT 32"),
        ("set_mute", (True,), "%1AVMT 21"),
        ("set_mute", (False,), "%1AVMT 20"),
    ],
)
def test_commands_are_sent(method: str, args: tuple, command: str) -> None:
    projector = FakeProjector()

    run_with(projector, lambda client: getattr(client, method)(*args))

    assert projector.received == [command]


@pytest.mark.parametrize(
    ("chunks", "eof", "line"),
    [
        ([b"%1POWR=1\r"], False, "%1POWR=1"),
        ([b"%1PO", b"WR=1\r"], False, "%1POWR=1"),
        ([b"%1POWR=1\r%1AVMT=30\r"], False, "%1POWR=1"),
        ([b"%1POWR=1"], True, "%1POWR=1"),
    ],
)
def test_lines_are_read_up_to_the_carriage_return(
    chunks: list[bytes], eof: bool, line: str
) -> None:
    async def read() -> str:
        reader = asyncio.StreamReader()
        for chunk in chunks:
            reader.feed_data(chunk)
        if eof:
            reader.feed_eof()
        return await PJLinkClient._read_line(reader)

    assert run(read()) == line


def test_reading_a_closed_connection_raises() -> None:
    async def read() -> str:
        reader = asyncio.StreamReader()
        reader.feed_eof()
        return await PJLinkClient._read_line(reader)

    with pytest.raises(ConnectionError, match=r"^Connection closed by the projector$"):
        run(read())


def test_closing_a_session_suppresses_errors() -> None:
    writer = MagicMock()
    writer.wait_closed = AsyncMock(side_effect=ConnectionResetError("reset"))
    session = PJLinkClient._Session(reader=MagicMock(), writer=writer)

    run(PJLinkClient("127.0.0.1", 4352, "")._close_session(session))

    writer.close.assert_called_once_with()


def test_send_raw_returns_the_reply() -> None:
    projector = FakeProjector({"%3RCNC 4": "%3RCNC=OK"})

    assert run_with(projector, lambda client: client.send_raw("%3RCNC 4")) == (
        "%3RCNC=OK"
    )
    assert projector.received == ["%3RCNC 4"]


@pytest.mark.parametrize("reply", ["%3RCNC=ERR2", "%3RCNC=ERR4", "%3RCNC=ERRA"])
def test_send_raw_raises_for_error_replies(reply: str) -> None:
    projector = FakeProjector({"%3RCNC 4": reply})

    with pytest.raises(PJLinkError, match=rf"^Projector rejected '%3RCNC 4': {reply}$"):
        run_with(projector, lambda client: client.send_raw("%3RCNC 4"))


def test_send_raw_returns_replies_without_a_value() -> None:
    projector = FakeProjector({"%3RCNC 4": "%3RCNC"})

    assert run_with(projector, lambda client: client.send_raw("%3RCNC 4")) == "%3RCNC"


def test_commands_ignore_error_replies() -> None:
    projector = FakeProjector({"%1POWR 1": "%1POWR=ERR2"})

    run_with(projector, lambda client: client.power_on())

    assert projector.received == ["%1POWR 1"]


def test_password_is_sent_as_md5_digest_of_password_and_seed() -> None:
    projector = FakeProjector(
        {"%1POWR ?": "%1POWR=1"}, greeting="PJLINK 1 498e4a67", auth_reply="OK"
    )

    state = run_with(
        projector, lambda client: client.get_power(), password="JBMIAProjectorLink"
    )

    assert state is AwolValerionStates.ON
    # AWOL Link deviates from the PJLink specification, which hashes seed + password
    # and prefixes the digest to the first command.
    assert projector.digests == [
        hashlib.md5(b"JBMIAProjectorLink498e4a67").hexdigest()  # noqa: S324
    ]


def test_seed_is_the_third_space_separated_part_of_the_challenge() -> None:
    projector = FakeProjector(
        {"%1POWR ?": "%1POWR=1"}, greeting="PJLINK 1  498e4a67", auth_reply="OK"
    )

    run_with(projector, lambda client: client.get_power(), password="secret")

    assert projector.digests == [hashlib.md5(b"secret").hexdigest()]  # noqa: S324


@pytest.mark.parametrize("password", [None, ""])
def test_missing_password_is_hashed_as_empty_password(password: str | None) -> None:
    projector = FakeProjector(
        {"%1POWR ?": "%1POWR=1"}, greeting="PJLINK 1 498e4a67", auth_reply="OK"
    )

    async def main() -> None:
        async with projector:
            if password is None:
                client = PJLinkClient("127.0.0.1", projector.port)
            else:
                client = PJLinkClient("127.0.0.1", projector.port, password)
            await client.get_power()

    run(main())

    assert projector.digests == [hashlib.md5(b"498e4a67").hexdigest()]  # noqa: S324


def test_wrong_password_raises_an_auth_error() -> None:
    projector = FakeProjector(greeting="PJLINK 1 498e4a67", auth_reply="PJLINK ERRA")

    with pytest.raises(PJLinkAuthError, match=r"^Invalid PJLink password$"):
        run_with(projector, lambda client: client.get_power(), password="wrong")

    assert projector.received == []


def test_auth_error_greeting_raises_an_auth_error() -> None:
    projector = FakeProjector(greeting="PJLINK ERRA")

    with pytest.raises(PJLinkAuthError, match=r"^Authentication required$"):
        run_with(projector, lambda client: client.get_power())


def test_malformed_auth_challenge_raises_a_protocol_error() -> None:
    projector = FakeProjector(greeting="PJLINK 1")

    with pytest.raises(
        PJLinkError, match=r"^Malformed authentication challenge$"
    ) as err:
        run_with(projector, lambda client: client.get_power())

    assert not isinstance(err.value, PJLinkAuthError)


def test_auth_error_reply_to_a_command_raises_an_auth_error() -> None:
    projector = FakeProjector({"%1POWR ?": "PJLINK ERRA"})

    with pytest.raises(PJLinkAuthError, match=r"^Invalid PJLink password$"):
        run_with(projector, lambda client: client.get_power())


def test_unreachable_projector_raises_os_error() -> None:
    async def main() -> None:
        await PJLinkClient("127.0.0.1", unused_port()).get_power()

    with pytest.raises(ConnectionRefusedError):
        run(main())


def test_silent_projector_times_out() -> None:
    async def main() -> None:
        async def silent(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            await reader.read()
            writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            await PJLinkClient("127.0.0.1", port).get_power()

    with pytest.raises(TimeoutError):
        run(main())


@pytest.mark.parametrize(
    "projector",
    [
        FakeProjector(greeting="PJLINK 1 498e4a67", auth_reply=None),
        FakeProjector({"%1POWR ?": None}),
    ],
    ids=["auth reply", "command reply"],
)
def test_missing_reply_times_out(projector: FakeProjector) -> None:
    with pytest.raises(TimeoutError):
        run_with(projector, lambda client: client.get_power())


def test_connecting_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(*_args: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(pjlink.asyncio, "open_connection", hang)

    with pytest.raises(TimeoutError):
        run(PJLinkClient("127.0.0.1", 4352).get_power())


def test_cancelled_handshake_closes_the_connection() -> None:
    projector = FakeProjector(greeting=None)

    async def cancel_while_waiting_for_the_greeting(client: PJLinkClient) -> None:
        task = asyncio.create_task(client.get_power())
        # Long enough to connect, far shorter than the patched greeting timeout.
        await asyncio.sleep(0.1)
        assert projector.connections == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run_with(projector, cancel_while_waiting_for_the_greeting)


@pytest.mark.parametrize(
    "projector",
    [
        FakeProjector({"%1NAME ?": b"%1NAME=Caf\xe9"}),
        FakeProjector({"%1NAME ?": "%1NAME=Caf\ufffd"}, greeting=b"PJLINK 0 \xe9"),
        FakeProjector(
            {"%1NAME ?": "%1NAME=Caf\ufffd"},
            greeting="PJLINK 1 498e4a67",
            auth_reply=b"OK \xe9",
        ),
    ],
    ids=["command reply", "greeting", "auth reply"],
)
def test_invalid_utf8_is_replaced(projector: FakeProjector) -> None:
    name = run_with(projector, lambda client: client.get_identity()).name

    assert name == "Caf\ufffd"


def test_failed_session_is_closed_even_if_closing_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = MagicMock()
    writer.wait_closed = AsyncMock(side_effect=ConnectionResetError)

    async def open_connection(
        *_args: object,
    ) -> tuple[asyncio.StreamReader, MagicMock]:
        reader = asyncio.StreamReader()
        reader.feed_data(b"PJLINK ERRA\r")
        return reader, writer

    monkeypatch.setattr(pjlink.asyncio, "open_connection", open_connection)

    with pytest.raises(PJLinkAuthError):
        run(PJLinkClient("127.0.0.1", 4352).get_power())

    writer.close.assert_called_once_with()


def test_get_identity_queries_the_static_information() -> None:
    projector = FakeProjector(IDENTITY_RESPONSES)

    identity = run_with(projector, lambda client: client.get_identity())

    assert identity == PJLinkIdentity(
        name="Living Room",
        manufacturer="AWOL Vision",
        product="Valerion VisionMaster Max",
        other_info="Firmware 1.2",
        sw_version="V1.0.17",
        rec_resolution="3840x2160",
        input_ids=["31", "32", "33", "30"],
    )
    assert projector.received == list(IDENTITY_RESPONSES)
    assert projector.connections == 1


def test_get_identity_uses_empty_values_for_errors() -> None:
    identity = run_with(FakeProjector(), lambda client: client.get_identity())

    assert identity == PJLinkIdentity()


def test_poll_of_an_unreachable_projector_returns_an_unreachable_status() -> None:
    async def main() -> PJLinkStatus:
        return await PJLinkClient("127.0.0.1", unused_port()).poll()

    status = run(main())

    assert status.reachable is False
    assert status.power is AwolValerionStates.UNAVAILABLE


def test_poll_raises_auth_errors() -> None:
    projector = FakeProjector(greeting="PJLINK ERRA")

    with pytest.raises(PJLinkAuthError):
        run_with(projector, lambda client: client.poll())


def test_poll_returns_unreachable_status_on_protocol_errors() -> None:
    status = run_with(FakeProjector(greeting="PJLINK 1"), lambda client: client.poll())

    assert status.reachable is False


@pytest.mark.parametrize("reply", ["%1POWR=0", "%1POWR=2"])
def test_poll_of_a_projector_in_standby_only_queries_the_power(reply: str) -> None:
    projector = FakeProjector({**ON_RESPONSES, "%1POWR ?": reply})

    status = run_with(projector, lambda client: client.poll())

    assert projector.received == ["%1POWR ?"]
    assert status.reachable is True
    assert status.power is AwolValerionStates.OFF
    assert status.input_id is None
    assert status.volume == 0


@pytest.mark.parametrize("reply", ["%1POWR=ERR3", "%1POWR=3"])
def test_poll_with_an_invalid_power_reply_is_unreachable(reply: str) -> None:
    projector = FakeProjector({**ON_RESPONSES, "%1POWR ?": reply})

    status = run_with(projector, lambda client: client.poll())

    assert projector.received == ["%1POWR ?"]
    assert status.reachable is False
    assert status.power is AwolValerionStates.UNAVAILABLE


def test_poll_of_a_running_projector_reads_the_full_state() -> None:
    projector = FakeProjector(ON_RESPONSES)

    status = run_with(projector, lambda client: client.poll())

    assert projector.received == ON_POLL_COMMANDS
    assert projector.connections == 1
    assert status.reachable is True
    assert status.power is AwolValerionStates.ON
    assert status.input_id == "32"
    assert status.muted is True
    assert status.volume == 42
    assert status.input_resolution == "3840x2160"
    assert status.aspect_ratio_id == "3"
    assert status.color_temperature_id == "1"
    assert status.dynamic_tone_mapping_id == "2"
    assert status.ebl_id == "2"
    assert status.fan_speed == "1200 1300 1400"
    assert status.gamma_id == "3"
    assert status.laser_luminance == "7"
    assert status.motion_enhancement_id == "4"
    assert status.picture_mode == "Cinema"
    assert status.signal_info == SignalInfo(
        hdr=True, color_space="2", resolution="3840x2160"
    )
    assert status.temperature == "41 43 45"
    assert status.picture_mode_list == ["Standard", "Cinema", "Game"]


def test_poll_uses_defaults_for_error_replies() -> None:
    status = run_with(
        FakeProjector({"%1POWR ?": "%1POWR=1"}), lambda client: client.poll()
    )

    assert status.reachable is True
    assert status.input_id is None
    assert status.muted is False
    assert status.volume == 0
    assert status.input_resolution is None
    assert status.aspect_ratio_id is None
    assert status.signal_info is None
    assert status.picture_mode_list == []


@pytest.mark.parametrize(
    ("reply", "muted"),
    [
        ("%1AVMT=21", True),
        ("%1AVMT=11", False),
        ("%1AVMT=31", True),
        ("%1AVMT=30", False),
    ],
)
def test_poll_treats_audio_mute_as_muted(reply: str, muted: bool) -> None:
    projector = FakeProjector({**ON_RESPONSES, "%1AVMT ?": reply})

    assert run_with(projector, lambda client: client.poll()).muted is muted


@pytest.mark.parametrize(
    ("reply", "signal_info"),
    [
        ("%3SINF=1920x1080 0 8 0 0 60", SignalInfo(False, "0", "1920x1080")),
        ("%3SINF=1920x1080 0 8 0 1 60", SignalInfo(True, "0", "1920x1080")),
        ("%3SINF=1920x1080 0 8 0 2 60", SignalInfo(True, "0", "1920x1080")),
        ("%3SINF=1920x1080 0 8 0 0", None),
        ("%3SINF=1920x1080 0 8 0 0 60 1", None),
        ("%3SINF=1920x1080 0 8 0  0 60", None),
    ],
)
def test_poll_parses_the_signal_info(
    reply: str, signal_info: SignalInfo | None
) -> None:
    projector = FakeProjector({**ON_RESPONSES, "%3SINF ?": reply})

    assert run_with(projector, lambda client: client.poll()).signal_info == signal_info


def test_poll_keeps_the_values_read_before_the_connection_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    projector = FakeProjector(ON_RESPONSES, close_after=4)

    with caplog.at_level(logging.DEBUG, logger=pjlink.__name__):
        status = run_with(projector, lambda client: client.poll())

    assert "Poll aborted" in caplog.text

    assert status.reachable is True
    assert status.power is AwolValerionStates.ON
    assert status.volume == 42
    assert status.input_resolution is None
    assert status.picture_mode_list == []


def test_poll_raises_on_a_non_numeric_volume() -> None:
    projector = FakeProjector({**ON_RESPONSES, "%3VOLM ?": "%3VOLM=loud"})

    with pytest.raises(ValueError, match="invalid literal"):
        run_with(projector, lambda client: client.poll())


def test_poll_applies_the_identity_of_the_projector() -> None:
    projector = FakeProjector(
        {
            **ON_RESPONSES,
            **IDENTITY_RESPONSES,
            "%1INF2 ?": "%1INF2=AWOL Aetherion",
            "%1INST ?": "%1INST=31 99",
        }
    )

    async def scenario(client: PJLinkClient) -> PJLinkStatus:
        await client.get_identity()
        return await client.poll()

    status = run_with(projector, scenario)

    assert status.input_list == {"HDMI 1": "31", "Input 99": "99"}
    assert status.ebl_list == {"Off": "0", "On": "4"}


def test_poll_without_identity_has_no_inputs() -> None:
    status = run_with(FakeProjector(ON_RESPONSES), lambda client: client.poll())

    assert status.input_list == {}
    assert status.ebl_list == pjlink.EBL_LIST_VALERION
