"""Shared fixtures for the tests."""

import asyncio
import inspect
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.helpers import DeviceUnderTest
from uc_intg_awol_valerion.config import AwolValerionConfig
from uc_intg_awol_valerion.device import AwolValerionDevice
from uc_intg_awol_valerion.pjlink import PJLinkClient


@pytest.fixture
def projector(monkeypatch: pytest.MonkeyPatch) -> Iterator[DeviceUnderTest]:
    """Return a device whose PJLink client is replaced by a mock."""
    loop = asyncio.new_event_loop()
    try:
        device = AwolValerionDevice(
            AwolValerionConfig(
                identifier="valerion", name="Valerion", address="127.0.0.1", port=4352
            ),
            loop=loop,
        )
        client = AsyncMock(spec=PJLinkClient)
        push_update = MagicMock()
        monkeypatch.setattr(device, "_client", client)
        monkeypatch.setattr(device, "push_update", push_update)
        yield DeviceUnderTest(device, loop, client, push_update)
    finally:
        loop.close()


@pytest.fixture
def device_calls(
    projector: DeviceUnderTest, monkeypatch: pytest.MonkeyPatch
) -> MagicMock:
    """Replace the public device commands and record their calls."""
    recorder = MagicMock()
    for name, method in vars(AwolValerionDevice).items():
        # mutmut adds a copy of each method per mutant, with non-ASCII names.
        is_command = name.isascii() and not name.startswith("_")
        if not is_command or not inspect.iscoroutinefunction(method):
            continue
        if name in ("establish_connection", "poll_device"):
            continue
        mock = AsyncMock(return_value=True)
        recorder.attach_mock(mock, name)
        monkeypatch.setattr(projector.device, name, mock)
    return recorder
