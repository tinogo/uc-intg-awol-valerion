"""Helpers shared by the tests."""

import asyncio
from collections.abc import Coroutine, Mapping
from types import TracebackType
from typing import Any, NamedTuple, Self
from unittest.mock import AsyncMock, MagicMock

from ucapi_framework import Entity
from ucapi_framework.device import DeviceEvents

from uc_intg_awol_valerion.const import SimpleCommands
from uc_intg_awol_valerion.device import AwolValerionDevice
from uc_intg_awol_valerion.pjlink import PJLinkStatus


class DeviceUnderTest(NamedTuple):
    device: AwolValerionDevice
    loop: asyncio.AbstractEventLoop
    client: AsyncMock
    push_update: MagicMock

    @property
    def status(self) -> PJLinkStatus:
        return self.device.status

    def run[T](self, coroutine: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(coroutine)


def is_subscribed(entity: Entity, device: AwolValerionDevice) -> bool:
    """Return whether the entity listens to the update events of the device."""
    return entity._handle_device_update in device.events.listeners(DeviceEvents.UPDATE)


type Reply = str | bytes | None


class FakeProjector:
    """A local TCP server that answers PJLink commands like a projector.

    Every connection gets the greeting first. If the greeting requests
    authentication, the next line is recorded as the digest and answered with
    ``auth_reply``. Each following command line is answered from ``responses``;
    unknown commands get an ``ERR1`` reply. Replies are sent as given if they are
    bytes; a ``None`` reply is never sent, so the client times out.
    """

    def __init__(
        self,
        responses: Mapping[str, Reply] | None = None,
        greeting: Reply = "PJLINK 0",
        auth_reply: Reply = "",
        close_after: int | None = None,
    ) -> None:
        self.responses = responses or {}
        self.greeting = greeting
        self.auth_reply = auth_reply
        self.close_after = close_after
        self.received: list[str] = []
        self.digests: list[str] = []
        self.connections = 0
        self.port = 0
        self._server: asyncio.Server | None = None

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        try:
            await self._reply(reader, writer, self.greeting)
            if self.greeting is not None and self._encode(self.greeting).startswith(
                b"PJLINK 1"
            ):
                self.digests.append(await self._read_line(reader))
                await self._reply(reader, writer, self.auth_reply)
            while True:
                if self.close_after is not None and len(self.received) >= (
                    self.close_after
                ):
                    break
                command = await self._read_line(reader)
                self.received.append(command)
                reply = self.responses.get(command, f"{command.split(' ')[0]}=ERR1")
                await self._reply(reader, writer, reply)
        except asyncio.IncompleteReadError, ConnectionError:
            pass
        finally:
            writer.close()

    @staticmethod
    def _encode(reply: str | bytes) -> bytes:
        return reply if isinstance(reply, bytes) else reply.encode()

    async def _reply(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, reply: Reply
    ) -> None:
        if reply is None:
            # Stay silent until the client gives up and closes the connection.
            await reader.read()
            raise ConnectionError
        writer.write(self._encode(reply) + b"\r")
        await writer.drain()

    @staticmethod
    async def _read_line(reader: asyncio.StreamReader) -> str:
        return (await reader.readuntil(b"\r")).decode().removesuffix("\r")


# The device command that each simple command is expected to call.
SIMPLE_COMMAND_METHODS = {
    SimpleCommands.VOLUME_UP: "volume_up",
    SimpleCommands.VOLUME_DOWN: "volume_down",
    SimpleCommands.MUTE_ON: "mute_on",
    SimpleCommands.MUTE_OFF: "mute_off",
    SimpleCommands.MUTE_TOGGLE: "mute_toggle",
    SimpleCommands.CURSOR_UP: "cursor_up",
    SimpleCommands.CURSOR_DOWN: "cursor_down",
    SimpleCommands.CURSOR_LEFT: "cursor_left",
    SimpleCommands.CURSOR_RIGHT: "cursor_right",
    SimpleCommands.CURSOR_ENTER: "cursor_enter",
    SimpleCommands.BACK: "back",
    SimpleCommands.MENU: "menu",
    SimpleCommands.SETTINGS: "settings",
    SimpleCommands.HOME: "home",
}
