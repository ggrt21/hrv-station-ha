"""Polling coordinator for the HRV Station."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AuthError, HrvStationApi, HrvStationError
from .const import (
    CONF_KIND,
    DOMAIN,
    KIND_HRV,
    PEAKS_EVERY_N_POLLS,
    SCAN_INTERVAL,
    kind_of,
)

_LOGGER = logging.getLogger(__name__)

type HrvStationConfigEntry = ConfigEntry[HrvStationCoordinator]


@dataclass
class HrvStationData:
    """Latest snapshot from the station."""

    state: dict[str, Any]
    peaks: dict[str, Any] | None = None
    info: dict[str, Any] = field(default_factory=dict)


class HrvStationCoordinator(DataUpdateCoordinator[HrvStationData]):
    """Poll /state every 10 s; /peaks every 60 s on the HRV Station only."""

    config_entry: HrvStationConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: HrvStationConfigEntry, api: HrvStationApi
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.api = api
        # Entries made before 1.3.0 have no kind: they are HRV Stations.
        self.kind = kind_of(entry.data.get(CONF_KIND))
        self.info: dict[str, Any] = {}
        self._polls = 0
        self._peaks_due = True

    async def _async_setup(self) -> None:
        """Check the host still answers as the paired station."""
        try:
            info = await self.api.get_info()
        except HrvStationError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
            ) from err
        if (
            str(info.get("id", "")) != self.config_entry.unique_id
            or kind_of(info.get(CONF_KIND)) != self.kind
        ):
            raise ConfigEntryError(
                translation_domain=DOMAIN,
                translation_key="wrong_device",
                translation_placeholders={"host": self.api.host},
            )
        self.info = info

    def request_peaks_refresh(self) -> None:
        """Read /peaks on the next update."""
        self._peaks_due = True

    async def _async_update_data(self) -> HrvStationData:
        try:
            state = await self.api.get_state()
        except AuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="not_paired"
            ) from err
        except HrvStationError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": err.reason or type(err).__name__},
            ) from err

        peaks = self.data.peaks if self.data else None
        if self.kind != KIND_HRV:
            # Only the HRV Station has /peaks.
            return HrvStationData(state=state, peaks=None, info=self.info)
        self._polls += 1
        if self._peaks_due or self._polls % PEAKS_EVERY_N_POLLS == 0:
            try:
                peaks = await self.api.get_peaks()
                self._peaks_due = False
            except AuthError as err:
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN, translation_key="not_paired"
                ) from err
            except HrvStationError as err:
                # State is good; keep the last peak list and try again next poll.
                _LOGGER.debug("Reading /peaks failed: %s", err.reason)
                self._peaks_due = True

        return HrvStationData(state=state, peaks=peaks, info=self.info)
