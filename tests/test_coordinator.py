"""Coordinator: how polling failures are sorted and logged."""

from __future__ import annotations

import logging

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.helpers.update_coordinator import (
    UpdateFailed,
    UpdateFailedUnreachable,
)

from custom_components.hb_rf_eth.const import DOMAIN

from .conftest import HOST, mock_device_api

COORDINATOR_LOGGER = f"custom_components.{DOMAIN}.coordinator"
BASE_URL = f"http://{HOST}"

pytestmark = pytest.mark.usefixtures("config_entry")


async def _started_coordinator(hass, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return hass.data[DOMAIN][config_entry.entry_id]["coordinator"]


def _logged(caplog, level: int) -> list[str]:
    """Messages the coordinator itself has logged at the given level."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == COORDINATOR_LOGGER and record.levelno == level
    ]


async def test_unreachable_gateway_is_logged_once_at_info_level(
    hass, aioclient_mock, config_entry, caplog
):
    """A gateway that cannot be reached is not an error in the log."""
    coordinator = await _started_coordinator(hass, config_entry)

    # The gateway went offline: the request dies at the network level.
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{BASE_URL}/sysinfo.json", exc=aiohttp.ClientConnectionError("refused")
    )
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        assert isinstance(coordinator.last_exception, UpdateFailedUnreachable)
        assert coordinator.last_exception.translation_domain == DOMAIN
        assert coordinator.last_exception.translation_key == "update_unreachable"
        # The log line carries the translated message and the cause.
        assert str(coordinator.last_exception) == "The gateway is not reachable: refused"
        assert coordinator.last_update_success is False
        # Only the first failed poll is logged, and as info rather than error.
        assert _logged(caplog, logging.ERROR) == []
        unreachable = [
            message
            for message in _logged(caplog, logging.INFO)
            if "is unavailable" in message
        ]
        assert unreachable == [
            "hb_rf_eth 10.0.0.42 is unavailable: The gateway is not reachable: refused"
        ]

        # Back online: the recovery is announced the same way.
        aioclient_mock.clear_requests()
        mock_device_api(aioclient_mock)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert coordinator.last_update_success is True
    assert _logged(caplog, logging.ERROR) == []
    assert sum("recovered" in message for message in _logged(caplog, logging.INFO)) == 1


@pytest.mark.parametrize(
    "broken_answer",
    [
        pytest.param({"json": {"sysInfo": []}}, id="unusable-body"),
        pytest.param({"status": 503}, id="http-error"),
    ],
)
async def test_broken_answer_from_reachable_gateway_stays_an_error(
    hass, aioclient_mock, config_entry, caplog, broken_answer
):
    """A reachable gateway with a broken answer is a real error, not 'offline'."""
    coordinator = await _started_coordinator(hass, config_entry)

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}/sysinfo.json", **broken_answer)
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert not isinstance(coordinator.last_exception, UpdateFailedUnreachable)
    assert len(_logged(caplog, logging.ERROR)) == 1
    assert _logged(caplog, logging.INFO) == []


async def test_rejected_credentials_start_reauth(hass, aioclient_mock, config_entry):
    """A password changed on the gateway hands over to the reauth flow."""
    coordinator = await _started_coordinator(hass, config_entry)

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{BASE_URL}/login.json", status=401)
    aioclient_mock.get(f"{BASE_URL}/sysinfo.json", status=401)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    reauth_flows = [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["context"]["source"] == SOURCE_REAUTH
        and flow["context"].get("entry_id") == config_entry.entry_id
    ]
    assert len(reauth_flows) == 1
    assert coordinator.last_update_success is False
