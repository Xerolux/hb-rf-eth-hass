"""DataUpdateCoordinator for the HB-RF-ETH gateway."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)

from .api import (
    HbRfEthApiError,
    HbRfEthAuthError,
    HbRfEthClient,
    HbRfEthConnectionError,
)
from .const import DEFAULT_POLL_INTERVAL_SECONDS, DOMAIN

_LOGGER = logging.getLogger(__name__)
_DEVICE_METADATA_INTERVAL = timedelta(minutes=10)


class HbRfEthCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(
        self,
        hass: HomeAssistant,
        client: HbRfEthClient,
        host: str,
        poll_interval: int = DEFAULT_POLL_INTERVAL_SECONDS,
        *,
        config_entry: ConfigEntry,
        original_host: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN} {host}",
            update_interval=timedelta(seconds=poll_interval),
            always_update=False,
        )
        self.client = client
        self.host = host
        self.original_host = original_host
        self._metadata_unsub: Callable[[], None] | None = None
        self._metadata_task: asyncio.Task[None] | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            sysinfo = await self.client.async_sysinfo()
        except HbRfEthAuthError as err:
            # Credentials were valid at setup but the device rejects them
            # now (password changed): hand over to the reauth flow.
            raise ConfigEntryAuthFailed(str(err)) from err
        except HbRfEthConnectionError as err:
            # The gateway does not answer at all (offline, wrong address).
            # Reported once at info level: an offline period is not an error.
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="update_unreachable",
                translation_placeholders={"error": str(err)},
            ) from err
        except HbRfEthApiError as err:
            raise UpdateFailed(str(err)) from err
        update_status: dict[str, Any] = {}
        try:
            update_status = await self.client.async_update_status()
        except HbRfEthApiError as err:
            _LOGGER.debug("update status unavailable: %s", err)
        self._async_refresh_device_entry(sysinfo)
        return {"sysinfo": sysinfo, "update": update_status}

    @property
    def sysinfo(self) -> dict[str, Any]:
        return (self.data or {}).get("sysinfo") or {}

    def device_info(self, info: dict[str, Any] | None = None) -> DeviceInfo:
        """The gateway's identity as it reports it in its sysinfo."""
        info = self.sysinfo if info is None else info
        reported = {
            "name": info.get("hostname") or self.host,
            "sw_version": info.get("currentVersion"),
            "hw_version": info.get("boardRevision"),
            "serial_number": info.get("serial"),
        }
        return DeviceInfo(
            identifiers={(DOMAIN, self.original_host)},
            manufacturer="Xerolux",
            model="HB-RF-ETH-ng",
            # Unset DeviceInfo fields leave the registry entry untouched.
            **{key: value for key, value in reported.items() if value},
        )

    @callback
    def _async_existing_device(self) -> device_registry.DeviceEntry | None:
        """Find only this entry's existing REST device, not the MQTT device."""
        device = device_registry.async_get(self.hass).async_get_device(
            identifiers={(DOMAIN, self.original_host)}
        )
        if device is not None and self.config_entry.entry_id in device.config_entries:
            return device
        return None

    @callback
    def _async_refresh_device_entry(self, sysinfo: dict[str, Any]) -> None:
        """Keep an existing device entry in step with the gateway."""
        device = self._async_existing_device()
        if device is None:
            return
        info = self.device_info(sysinfo)
        # A partial response must not replace known metadata with a fallback.
        changes = {
            field: info[field]
            for field in ("name", "sw_version", "hw_version", "serial_number")
            if isinstance(info.get(field), str)
            and info[field]
            and (field != "name" or sysinfo.get("hostname"))
            and info[field] != getattr(device, field)
        }
        if changes:
            device_registry.async_get(self.hass).async_update_device(device.id, **changes)

    @callback
    def async_start_metadata_refresh(self) -> None:
        """In services-only mode, refresh just an existing device every 10 min."""
        if (
            self._metadata_unsub is not None
            or self.config_entry.pref_disable_polling
            or self._async_existing_device() is None
        ):
            return
        self._metadata_unsub = async_track_time_interval(
            self.hass,
            self._async_schedule_metadata_refresh,
            _DEVICE_METADATA_INTERVAL,
            name="HB-RF-ETH device metadata",
            cancel_on_shutdown=True,
        )

    @callback
    def _async_schedule_metadata_refresh(self, _now: datetime) -> None:
        if (
            self._metadata_unsub is None
            or self.config_entry.pref_disable_polling
            or self._async_existing_device() is None
            or (self._metadata_task is not None and not self._metadata_task.done())
        ):
            return
        self._metadata_task = self.config_entry.async_create_background_task(
            self.hass, self._async_refresh_metadata(), "HB-RF-ETH device metadata"
        )

    async def _async_refresh_metadata(self) -> None:
        """Read sysinfo only; don't run the full entity coordinator or write."""
        try:
            sysinfo = await self.client.async_sysinfo()
        except HbRfEthAuthError:
            self.config_entry.async_start_reauth(self.hass)
            return
        except HbRfEthApiError:
            # Keep the last known metadata. The next interval retries.
            _LOGGER.debug("Device metadata refresh unavailable")
            return
        if not self.config_entry.pref_disable_polling:
            self._async_refresh_device_entry(sysinfo)

    async def async_stop_metadata_refresh(self) -> None:
        """Cancel the interval and in-flight work before closing the client."""
        if self._metadata_unsub is not None:
            self._metadata_unsub()
            self._metadata_unsub = None
        if self._metadata_task is not None:
            self._metadata_task.cancel()
            await asyncio.gather(self._metadata_task, return_exceptions=True)
            self._metadata_task = None


class HbRfEthEntity(CoordinatorEntity[HbRfEthCoordinator]):
    """Shared device info for all entities of one gateway."""

    def __init__(self, coordinator: HbRfEthCoordinator) -> None:
        super().__init__(coordinator)
        # The first refresh ran before any platform is set up, so the
        # gateway's own details are already known here.
        self._attr_device_info = coordinator.device_info()


def services_only(entry) -> bool:
    """True when the entry runs in services-only coexistence mode.

    Used by installations that take their entities from the firmware's
    native MQTT/HA auto-discovery: the integration then registers no
    entities and only provides its services (backup/restore/log/...).
    """
    from .const import CONF_SERVICES_ONLY, DEFAULT_OPTIONS

    options = {**DEFAULT_OPTIONS, **(entry.options or {})}
    return bool(options.get(CONF_SERVICES_ONLY, False))
