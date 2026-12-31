"""Setup, entities and the domain services (backup/restore/log/restart)."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed_exact

from custom_components.hb_rf_eth.api import HbRfEthConnectionError
from custom_components.hb_rf_eth.const import CONF_SERVICES_ONLY, DOMAIN

from .conftest import (
    BACKUP_RESPONSE,
    HOST,
    LOGIN_RESPONSE,
    SERIAL,
    SYSINFO_RESPONSE,
    UPDATE_STATUS_RESPONSE,
)

pytestmark = pytest.mark.usefixtures("config_entry")


def _mock_gateway_firmware(aioclient_mock, version: str) -> None:
    """The gateway reports the given firmware version on the next poll."""
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"http://{HOST}/login.json", json=LOGIN_RESPONSE)
    aioclient_mock.get(
        f"http://{HOST}/sysinfo.json",
        json={"sysInfo": {**SYSINFO_RESPONSE["sysInfo"], "currentVersion": version}},
    )
    aioclient_mock.get(f"http://{HOST}/api/update/status", json=UPDATE_STATUS_RESPONSE)


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """The backup, restore and log actions write into the configuration folder.

    Each test gets its own temporary copy, so no backup or log file is left
    behind in the shared tests/testing_config of the checkout.
    """
    return hass_tmp_config_dir


async def test_setup_creates_entities(hass, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    expected = {
        ("update", f"{HOST}-firmware-update"),
        ("update", f"{HOST}-webui-update"),
    }
    for platform, unique_id in expected:
        assert registry.async_get_entity_id(platform, DOMAIN, unique_id)
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"{HOST}-ethernet_connected")
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{HOST}-cpuUsage")


async def test_device_carries_gateway_details(hass, config_entry):
    """The device page shows what the gateway reports about itself."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    registry = dr.async_get(hass)
    device = dr.async_entries_for_config_entry(registry, config_entry.entry_id)[0]
    assert device.name == "hb-rf-eth-test"
    assert device.manufacturer == "Xerolux"
    assert device.model == "HB-RF-ETH-ng"
    assert device.sw_version == "2.4.0"
    assert device.hw_version == "REV 1.10 (PUB)"
    assert device.serial_number == SERIAL


def _gateway_device(hass, config_entry):
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)
    assert devices, "gateway device not found"
    return devices[0]


async def test_device_shows_new_firmware_version_without_reload(
    hass, aioclient_mock, config_entry
):
    """A gateway firmware update reaches the device page on the next poll."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert _gateway_device(hass, config_entry).sw_version == "2.4.0"

    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    assert coordinator._metadata_unsub is None
    _mock_gateway_firmware(aioclient_mock, "2.4.1")
    async_fire_time_changed_exact(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _gateway_device(hass, config_entry).sw_version == "2.4.1"


async def _switch_services_only(hass, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    hass.config_entries.async_update_entry(config_entry, options={CONF_SERVICES_ONLY: True})
    await hass.async_block_till_done()
    return hass.data[DOMAIN][config_entry.entry_id]["coordinator"]


async def _tick_metadata(hass, minutes=10):
    async_fire_time_changed_exact(hass, dt_util.utcnow() + timedelta(minutes=minutes, seconds=1))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_services_only_keeps_existing_device_details_current(
    hass, aioclient_mock, config_entry
):
    """The actual 10-minute timer reads sysinfo, not the full REST poll."""
    coordinator = await _switch_services_only(hass, config_entry)
    from homeassistant.helpers import entity_registry as er

    assert er.async_entries_for_config_entry(er.async_get(hass), config_entry.entry_id) == []
    assert _gateway_device(hass, config_entry).sw_version == "2.4.0"
    assert coordinator._unsub_refresh is None
    _mock_gateway_firmware(aioclient_mock, "2.4.1")
    before = len(aioclient_mock.mock_calls)
    async_fire_time_changed_exact(hass, dt_util.utcnow() + timedelta(minutes=9))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(aioclient_mock.mock_calls) == before
    assert _gateway_device(hass, config_entry).sw_version == "2.4.0"

    await _tick_metadata(hass)
    assert _gateway_device(hass, config_entry).sw_version == "2.4.1"
    assert [(call[0], str(call[1])) for call in aioclient_mock.mock_calls[before:]] == [
        ("GET", f"http://{HOST}/sysinfo.json")
    ]
    assert coordinator._unsub_refresh is None
    with patch.object(dr.async_get(hass), "async_update_device") as update:
        await _tick_metadata(hass)
        update.assert_not_called()


async def test_services_only_from_scratch_creates_no_device(hass, config_entry, aioclient_mock):
    """No device and no extra polling when there never were REST entities."""
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_SERVICES_ONLY: True}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id) == []
    before = len(aioclient_mock.mock_calls)
    await _tick_metadata(hass)
    assert len(aioclient_mock.mock_calls) == before


async def test_services_only_metadata_respects_disabled_polling(hass, config_entry, aioclient_mock):
    await _switch_services_only(hass, config_entry)
    hass.config_entries.async_update_entry(config_entry, pref_disable_polling=True)
    await hass.async_block_till_done()
    before = len(aioclient_mock.mock_calls)
    await _tick_metadata(hass)
    assert len(aioclient_mock.mock_calls) == before


async def test_services_only_metadata_retains_values_after_failure_and_partial_response(
    hass, config_entry
):
    coordinator = await _switch_services_only(hass, config_entry)
    with patch.object(
        coordinator.client, "async_sysinfo",
        AsyncMock(side_effect=[HbRfEthConnectionError("offline"), {"currentVersion": "2.4.8"}]),
    ):
        await _tick_metadata(hass)
        assert _gateway_device(hass, config_entry).sw_version == "2.4.0"
        await _tick_metadata(hass)
    device = _gateway_device(hass, config_entry)
    assert device.sw_version == "2.4.8"
    assert device.name == "hb-rf-eth-test"
    assert device.hw_version == "REV 1.10 (PUB)"
    assert device.serial_number == SERIAL


async def test_services_only_metadata_cancels_running_request_on_unload(hass, config_entry):
    coordinator = await _switch_services_only(hass, config_entry)
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def stalled():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    with patch.object(coordinator.client, "async_sysinfo", side_effect=stalled) as read:
        async_fire_time_changed_exact(hass, dt_util.utcnow() + timedelta(minutes=10, seconds=1))
        await asyncio.wait_for(started.wait(), timeout=2)
        # Another tick must not overlap a live metadata request.
        async_fire_time_changed_exact(hass, dt_util.utcnow() + timedelta(minutes=10, seconds=1))
        await hass.async_block_till_done()
        assert read.call_count == 1
        assert await hass.config_entries.async_unload(config_entry.entry_id)
        assert cancelled.is_set()
        await _tick_metadata(hass)
        assert read.call_count == 1


async def test_unload(hass, config_entry):
    from homeassistant.config_entries import ConfigEntryState

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED


def _device_id(hass, entry) -> str:
    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
    assert devices, "gateway device not found"
    return devices[0].id


async def _backup(hass, aioclient_mock, config_entry) -> Path:
    """Run the backup action once and return the written file."""
    aioclient_mock.get(f"http://{HOST}/api/backup", json=BACKUP_RESPONSE)
    response = await hass.services.async_call(
        DOMAIN,
        "backup",
        {"device_id": _device_id(hass, config_entry)},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()
    return Path(hass.config.path("hb_rf_eth_backups")) / response["filename"]


async def test_backup_service_writes_file(hass, aioclient_mock, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    path = await _backup(hass, aioclient_mock, config_entry)
    assert path.name.startswith(SERIAL) and path.name.endswith(".json")
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored == BACKUP_RESPONSE


async def test_backup_file_is_owner_only(hass, aioclient_mock, config_entry):
    """The backup contains credentials: nobody but the owner may read it."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    path = await _backup(hass, aioclient_mock, config_entry)
    assert path.stat().st_mode & 0o077 == 0


async def test_restore_service_roundtrip(hass, aioclient_mock, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    path = await _backup(hass, aioclient_mock, config_entry)

    aioclient_mock.post(f"http://{HOST}/api/restore", json={"success": True})
    result = await hass.services.async_call(
        DOMAIN,
        "restore",
        {"device_id": _device_id(hass, config_entry), "filename": path.name},
        blocking=True,
        return_response=True,
    )
    assert result == {"filename": path.name, "restored": True}


async def test_restore_rejects_path_traversal(hass, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "restore",
            {"device_id": _device_id(hass, config_entry), "filename": "../../etc/passwd.json"},
            blocking=True,
        )


async def test_restore_rejects_missing_file(hass, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "restore",
            {"device_id": _device_id(hass, config_entry), "filename": "nope.json"},
            blocking=True,
        )


async def test_download_log_service(hass, aioclient_mock, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.get(
        f"http://{HOST}/api/log/download", text="Tür geöffnet"
    )
    response = await hass.services.async_call(
        DOMAIN,
        "download_log",
        {"device_id": _device_id(hass, config_entry)},
        blocking=True,
        return_response=True,
    )
    assert response["bytes"] == len("Tür geöffnet".encode())
    path = Path(hass.config.path("hb_rf_eth_backups")) / response["filename"]
    assert path.read_text(encoding="utf-8") == "Tür geöffnet"


async def test_restart_service(hass, aioclient_mock, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.post(f"http://{HOST}/api/restart", json={"success": True})
    await hass.services.async_call(
        DOMAIN, "restart", {"device_id": _device_id(hass, config_entry)}, blocking=True
    )


async def test_update_check_service(hass, aioclient_mock, config_entry):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.post(f"http://{HOST}/api/update/check", json={"outcome": "accepted"})
    response = await hass.services.async_call(
        DOMAIN,
        "update_check",
        {"device_id": _device_id(hass, config_entry), "channel": "beta"},
        blocking=True,
        return_response=True,
    )
    assert response == {"accepted": True, "channel": "beta"}


async def test_service_requires_target_with_multiple_gateways(
    hass, aioclient_mock, config_entry
):
    """The target-optional fallback only applies to a single gateway."""
    from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
    from pytest_homeassistant.common import MockConfigEntry

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    # Second, fully working gateway on another address.
    aioclient_mock.post("http://10.0.0.43/login.json", json=LOGIN_RESPONSE)
    aioclient_mock.get("http://10.0.0.43/sysinfo.json", json=SYSINFO_RESPONSE)
    aioclient_mock.get(
        "http://10.0.0.43/api/update/status", json={"state": "idle"}
    )
    entry2 = MockConfigEntry(
        domain=DOMAIN,
        title="second",
        data={CONF_HOST: "10.0.0.43", CONF_USERNAME: "admin", CONF_PASSWORD: "pw"},
        unique_id="SECOND8SERIAL",
    )
    entry2.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry2.entry_id)
    await hass.async_block_till_done()

    for target in ({}, {"device_id": [_device_id(hass, config_entry), _device_id(hass, entry2)]}):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "restart", target, blocking=True)


async def test_service_target_optional_with_single_gateway(
    hass, aioclient_mock, config_entry
):
    """Services-only mode has no entities to target: one gateway = no target."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.post(f"http://{HOST}/api/update/check", json={"outcome": "accepted"})
    response = await hass.services.async_call(
        DOMAIN,
        "update_check",
        {},
        blocking=True,
        return_response=True,
    )
    assert response == {"accepted": True, "channel": "configured"}


async def test_invalid_explicit_target_does_not_restart_single_gateway(
    hass, aioclient_mock, config_entry
):
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    aioclient_mock.post(f"http://{HOST}/api/restart", json={"success": True})

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "restart", {"device_id": "no-such-device"}, blocking=True
        )

    assert not any(str(call[1]).endswith("/api/restart") for call in aioclient_mock.mock_calls)
