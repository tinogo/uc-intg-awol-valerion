"""Tests for the setup flow."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from ucapi import IntegrationSetupError, RequestUserInput, SetupError

from uc_intg_awol_valerion import setup
from uc_intg_awol_valerion.config import AwolValerionConfig
from uc_intg_awol_valerion.pjlink import PJLinkAuthError, PJLinkIdentity
from uc_intg_awol_valerion.setup import AwolValerionSetupFlow

VALID_INPUT = {"address": " 192.168.1.20 ", "port": 4352, "password": "secret"}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the PJLink client of the setup module and return its instance."""
    instance = MagicMock()
    instance.is_reachable = AsyncMock(return_value=True)
    instance.get_identity = AsyncMock(return_value=PJLinkIdentity(product="Valerion"))
    client_class = MagicMock(return_value=instance)
    monkeypatch.setattr(setup, "PJLinkClient", client_class)
    instance.client_class = client_class
    return instance


def query_device(input_values: dict[str, Any]) -> Any:
    flow = AwolValerionSetupFlow(MagicMock(), driver=MagicMock())
    return asyncio.run(flow.query_device(input_values))


def test_manual_entry_form_asks_for_the_connection() -> None:
    form = AwolValerionSetupFlow(
        MagicMock(), driver=MagicMock()
    ).get_manual_entry_form()

    assert isinstance(form, RequestUserInput)
    assert [setting["id"] for setting in form.settings] == [
        "info",
        "address",
        "port",
        "password",
    ]
    assert form.settings[2]["field"] == {"number": {"value": 4352}}


@pytest.mark.parametrize(
    "input_values",
    [
        {},
        {"port": 4352},
        {"address": "", "port": 4352},
        {"address": "   ", "port": 4352},
        {"address": "192.168.1.20"},
        {"address": "192.168.1.20", "port": 0},
        {"address": "192.168.1.20", "port": "0"},
    ],
)
def test_incomplete_input_redisplays_the_form(
    client: MagicMock, input_values: dict[str, Any]
) -> None:
    result = query_device(input_values)

    assert isinstance(result, RequestUserInput)
    assert result.settings[1]["id"] == "address"
    client.client_class.assert_not_called()


def test_non_numeric_port_raises() -> None:
    with pytest.raises(ValueError, match="invalid literal"):
        query_device({"address": "192.168.1.20", "port": "abc"})


@pytest.mark.parametrize("reachable", [True, False])
def test_valid_input_creates_the_config(client: MagicMock, reachable: bool) -> None:
    client.is_reachable.return_value = reachable

    result = query_device(VALID_INPUT)

    assert result == AwolValerionConfig(
        identifier="192_168_1_20",
        name="AWOL Valerion projector (192.168.1.20)",
        address="192.168.1.20",
        port=4352,
        password="secret",
    )
    client.client_class.assert_called_once_with("192.168.1.20", 4352, "secret")
    client.is_reachable.assert_awaited_once_with()
    assert client.get_identity.await_count == (1 if reachable else 0)


def test_port_and_password_are_normalized(client: MagicMock) -> None:
    result = query_device({"address": "projector.local", "port": "4353"})

    assert isinstance(result, AwolValerionConfig)
    assert result.identifier == "projector_local"
    assert result.port == 4353
    assert result.password == ""
    client.client_class.assert_called_once_with("projector.local", 4353, "")


@pytest.mark.parametrize(
    ("error", "setup_error"),
    [
        (PJLinkAuthError("denied"), IntegrationSetupError.AUTHORIZATION_ERROR),
        (ConnectionRefusedError("refused"), IntegrationSetupError.CONNECTION_REFUSED),
        (TimeoutError("timeout"), IntegrationSetupError.TIMEOUT),
        (RuntimeError("boom"), IntegrationSetupError.CONNECTION_REFUSED),
    ],
)
@pytest.mark.parametrize("failing_call", ["is_reachable", "get_identity"])
def test_connection_errors_are_reported(
    client: MagicMock,
    error: Exception,
    setup_error: IntegrationSetupError,
    failing_call: str,
) -> None:
    getattr(client, failing_call).side_effect = error

    result = query_device(VALID_INPUT)

    assert isinstance(result, SetupError)
    assert result.error_type == setup_error
