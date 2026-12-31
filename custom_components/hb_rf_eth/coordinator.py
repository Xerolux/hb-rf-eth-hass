"""DataUpdateCoordinator for the HB-RF-ETH gateway."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry
from homeassistant.helpers.device_registry import DeviceInfo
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
    def _async_refresh_device_entry(self, sysinfo: dict[str, Any]) -> None:
        """Keep an existing device entry in step with the gateway.

        Entities apply the device info once, when they are added. After a
        firmware update - and in services-only mode, which registers no
        entities at all - nothing else would refresh the stored version.
        """
        registry = device_registry.async_get(self.hass)
        device = registry.async_get_device(
            identifiers={(DOMAIN, self.original_host)}
        )
        if device is None:
            return
        info = self.device_info(sysinfo)
        changes = {
            field: info[field]
            for field in ("name", "sw_version", "hw_version", "serial_number")
            if info.get(field) and info[field] != getattr(device, field)
        }
        if changes:
            registry.async_update_device(device.id, **changes)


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
