"""LAN Watch: a passive list of the devices on the home network.

Written here rather than installed from anywhere, and it sends nothing. It only
listens, on the Home Assistant box, to two kinds of broadcast every device makes:

  ARP    "who has the router's address?", which every active device asks regularly;
  DHCP   the request a device sends when it joins, which carries the name it gives.

From those it keeps a list of devices (hardware address, IP address, name, first and
last seen) in .storage/lan_watch and exposes it as sensor.lan_devices. A device never
seen before is marked `new` for a day; custom_templates/lan_watch.jinja turns that
into a House Alert.

What it cannot see: what any device sends to the internet. The router does not share
that with anything else on the network.

Enabled by `lan_watch:` in packages/lan_watch.yaml. Changing this code needs a restart.
"""

from __future__ import annotations

import logging
import socket
import time
from datetime import timedelta

import voluptuous as vol
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import discovery
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .core import (
    HOLD_HOURS,
    LEARN_HOURS,
    DeviceTable,
    Sighting,
    is_internal_interface,
    parse_arp,
    parse_dhcp,
)

_LOGGER = logging.getLogger(__name__)

DOMAIN = "lan_watch"
SIGNAL_UPDATE = f"{DOMAIN}_update"
SAVE_DELAY = 60
REFRESH = timedelta(minutes=5)
ETH_P_ARP = 0x0806

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Optional("learn_hours", default=LEARN_HOURS): cv.positive_float,
                vol.Optional("hold_hours", default=HOLD_HOURS): cv.positive_float,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


class Watcher:
    """Owns the two listening sockets and the device table."""

    def __init__(self, hass: HomeAssistant, table: DeviceTable, store: Store) -> None:
        self.hass = hass
        self.table = table
        self.store = store
        self.listening: list[str] = []
        self._socks: list[socket.socket] = []
        self._unsub = None

    def start(self) -> None:
        self._open("ARP", self._open_arp, self._read_arp)
        self._open("DHCP", self._open_dhcp, self._read_dhcp)
        self._unsub = async_track_time_interval(self.hass, self._refresh, REFRESH)

    def _open(self, label: str, opener, reader) -> None:
        # Either can be refused (no raw-socket permission, port already taken). The
        # other still works, so say so in the log and carry on.
        try:
            sock = opener()
        except OSError as err:
            _LOGGER.warning("LAN Watch cannot listen for %s: %s", label, err)
            return
        sock.setblocking(False)
        self.hass.loop.add_reader(sock.fileno(), reader, sock)
        self._socks.append(sock)
        self.listening.append(label)

    @staticmethod
    def _open_arp() -> socket.socket:
        return socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ARP))

    @staticmethod
    def _open_dhcp() -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 67))
        return sock

    @callback
    def _read_arp(self, sock: socket.socket) -> None:
        try:
            frame, addr = sock.recvfrom(128)
        except OSError:
            return
        if not is_internal_interface(addr[0]):
            self._saw(parse_arp(frame))

    @callback
    def _read_dhcp(self, sock: socket.socket) -> None:
        try:
            payload = sock.recv(1500)
        except OSError:
            return
        self._saw(parse_dhcp(payload))

    @callback
    def _saw(self, sighting: Sighting | None) -> None:
        if sighting is None:
            return
        if self.table.observe(sighting, time.time()):
            self.store.async_delay_save(self.table.as_dict, SAVE_DELAY)
            async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    @callback
    def _refresh(self, _now) -> None:
        self.table.prune(time.time())
        self.store.async_delay_save(self.table.as_dict, SAVE_DELAY)
        async_dispatcher_send(self.hass, SIGNAL_UPDATE)

    async def stop(self, _event=None) -> None:
        if self._unsub:
            self._unsub()
        for sock in self._socks:
            self.hass.loop.remove_reader(sock.fileno())
            sock.close()
        self._socks.clear()
        await self.store.async_save(self.table.as_dict())


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    conf = config[DOMAIN]
    store: Store = Store(hass, 1, DOMAIN)
    table = DeviceTable(
        await store.async_load(), learn_hours=conf["learn_hours"], hold_hours=conf["hold_hours"]
    )
    watcher = Watcher(hass, table, store)
    hass.data[DOMAIN] = watcher
    watcher.start()
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, watcher.stop)
    hass.async_create_task(discovery.async_load_platform(hass, "sensor", DOMAIN, {}, config))
    return True
