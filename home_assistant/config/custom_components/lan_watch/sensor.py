"""sensor.lan_devices: how many devices were on the network in the last day, and the list."""

from __future__ import annotations

import time

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType

from . import DOMAIN, SIGNAL_UPDATE, Watcher


async def async_setup_platform(
    hass: HomeAssistant,
    config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    if discovery_info is None:
        return
    async_add_entities([LanDevicesSensor(hass.data[DOMAIN])])


class LanDevicesSensor(SensorEntity):
    _attr_name = "LAN devices"
    _attr_unique_id = "lan_watch_devices"
    _attr_icon = "mdi:lan"
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    # The list holds the household's device names and addresses and changes often;
    # keep it out of the history database.
    _unrecorded_attributes = frozenset({"devices"})

    def __init__(self, watcher: Watcher) -> None:
        self._watcher = watcher
        self.entity_id = "sensor.lan_devices"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATE, self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> int:
        return self._watcher.table.active_count(time.time())

    @property
    def extra_state_attributes(self) -> dict:
        now = time.time()
        table = self._watcher.table
        return {
            "devices": table.listing(now),
            "total": len(table.devices),
            "learning_until": int(table.learning_until) if now < table.learning_until else None,
            "listening": list(self._watcher.listening),
        }
