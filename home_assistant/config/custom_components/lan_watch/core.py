"""The parts of LAN Watch that do not need Home Assistant: reading packets, keeping the list.

Kept free of Home Assistant imports so the tests can run it anywhere.
"""

from __future__ import annotations

import ipaddress
import struct
import time
from dataclasses import dataclass

LEARN_HOURS = 24
HOLD_HOURS = 24
FORGET_DAYS = 60
ACTIVE_HOURS = 24

# Interfaces that carry Home Assistant's own containers, not the house.
INTERNAL_INTERFACES = ("lo", "docker", "hassio", "veth", "br-")

_DHCP_MAGIC = b"\x63\x82\x53\x63"


@dataclass(frozen=True)
class Sighting:
    """One device announcing itself: who it is and, when known, where and what it calls itself."""

    mac: str
    ip: str | None = None
    name: str | None = None


def format_mac(raw: bytes) -> str:
    return ":".join(f"{b:02x}" for b in raw)


def _usable_mac(raw: bytes) -> bool:
    # All-zero is "nobody"; an odd first byte is a broadcast or group address.
    return len(raw) == 6 and any(raw) and not raw[0] & 1


def is_private_mac(mac: str) -> bool:
    """True for the made-up addresses phones use per network instead of their real one."""
    return bool(int(mac[:2], 16) & 2)


def parse_arp(frame: bytes) -> Sighting | None:
    """Read the sender out of an ARP frame (Ethernet header included).

    Every device broadcasts ARP to find the router, so this alone sees everything
    that is active on the network, without sending a single packet.
    """
    if len(frame) < 42 or frame[12:14] != b"\x08\x06":
        return None
    htype, ptype, hlen, plen = struct.unpack("!HHBB", frame[14:20])
    if (htype, ptype, hlen, plen) != (1, 0x0800, 6, 4):
        return None
    sender_mac, sender_ip = frame[22:28], frame[28:32]
    if not _usable_mac(sender_mac):
        return None
    # 0.0.0.0 is a device checking an address is free before taking it: it has no
    # address yet. 169.254.x.x is self-assigned and says nothing useful either.
    ip = None
    if any(sender_ip) and sender_ip[:2] != b"\xa9\xfe":
        ip = str(ipaddress.IPv4Address(sender_ip))
    return Sighting(format_mac(sender_mac), ip)


def parse_dhcp(payload: bytes) -> Sighting | None:
    """Read a DHCP request (UDP payload): the device, the name it gives, the address it wants.

    A device broadcasts one of these when it joins, which is where its name comes from.
    """
    if len(payload) < 240 or payload[0] != 1 or payload[236:240] != _DHCP_MAGIC:
        return None
    if payload[1] != 1 or payload[2] != 6:
        return None
    mac = payload[28:34]
    if not _usable_mac(mac):
        return None
    ip = payload[12:16] if any(payload[12:16]) else None
    name = None
    i = 240
    while i < len(payload):
        code = payload[i]
        if code == 255:
            break
        if code == 0:
            i += 1
            continue
        if i + 1 >= len(payload):
            break
        length = payload[i + 1]
        value = payload[i + 2 : i + 2 + length]
        if len(value) < length:
            break
        if code == 12:
            text = value.rstrip(b"\x00").decode("utf-8", "replace").strip()
            # A device chooses its own name, so keep only harmless characters.
            name = "".join(c for c in text if c.isalnum() or c in " -_.'()")[:40] or None
        elif code == 50 and length == 4:
            ip = value
        i += 2 + length
    return Sighting(format_mac(mac), str(ipaddress.IPv4Address(ip)) if ip else None, name)


def is_internal_interface(name: str) -> bool:
    return name.startswith(INTERNAL_INTERFACES)


class DeviceTable:
    """Every device seen on the network, and which of them are new.

    For the first `learn_hours` everything is taken as belonging to the house.
    After that a device never seen before is `new` for `hold_hours`, which is what
    raises the alert, and then it is simply part of the list.
    """

    def __init__(
        self,
        data: dict | None = None,
        *,
        learn_hours: float = LEARN_HOURS,
        hold_hours: float = HOLD_HOURS,
        now: float | None = None,
    ) -> None:
        data = data or {}
        self.created: float = data.get("created") or (time.time() if now is None else now)
        self.devices: dict[str, dict] = dict(data.get("devices") or {})
        self.learn_hours = learn_hours
        self.hold_hours = hold_hours

    def as_dict(self) -> dict:
        return {"created": self.created, "devices": self.devices}

    @property
    def learning_until(self) -> float:
        return self.created + self.learn_hours * 3600

    def observe(self, s: Sighting, now: float) -> bool:
        """Record a sighting. Returns True when it is news: a new device, address or name."""
        dev = self.devices.get(s.mac)
        if dev is None:
            self.devices[s.mac] = {
                "ip": s.ip,
                "name": s.name,
                "first_seen": now,
                "last_seen": now,
                "flagged": now >= self.learning_until,
            }
            return True
        dev["last_seen"] = now
        changed = False
        if s.ip and s.ip != dev.get("ip"):
            dev["ip"], changed = s.ip, True
        if s.name and s.name != dev.get("name"):
            dev["name"], changed = s.name, True
        return changed

    def is_new(self, dev: dict, now: float) -> bool:
        return bool(dev.get("flagged")) and now - dev["first_seen"] < self.hold_hours * 3600

    def prune(self, now: float) -> None:
        cutoff = now - FORGET_DAYS * 86400
        self.devices = {m: d for m, d in self.devices.items() if d["last_seen"] >= cutoff}

    def active_count(self, now: float) -> int:
        cutoff = now - ACTIVE_HOURS * 3600
        return sum(1 for d in self.devices.values() if d["last_seen"] >= cutoff)

    def listing(self, now: float, limit: int = 150) -> list[dict]:
        """Devices for display, new ones first, then most recently seen."""
        rows = [
            {
                "mac": mac,
                "ip": d.get("ip"),
                "name": d.get("name"),
                "first_seen": int(d["first_seen"]),
                "last_seen": int(d["last_seen"]),
                "new": self.is_new(d, now),
                "private": is_private_mac(mac),
            }
            for mac, d in self.devices.items()
        ]
        rows.sort(key=lambda r: (not r["new"], -r["last_seen"]))
        return rows[:limit]
