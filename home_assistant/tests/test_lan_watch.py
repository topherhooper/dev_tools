import importlib.util
import struct
import sys
from pathlib import Path

_PATH = Path(__file__).parent.parent / "config" / "custom_components" / "lan_watch" / "core.py"
_spec = importlib.util.spec_from_file_location("lan_watch_core", _PATH)
core = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = core  # dataclasses look the module up by name
_spec.loader.exec_module(core)

HOUR = 3600
MAC = bytes.fromhex("a4c138112233")
PHONE = bytes.fromhex("da1122334455")  # second-lowest bit of the first byte set: private


def arp_frame(sender_mac=MAC, sender_ip=(192, 168, 86, 43), op=1):
    eth = b"\xff" * 6 + sender_mac + b"\x08\x06"
    arp = struct.pack("!HHBBH", 1, 0x0800, 6, 4, op) + sender_mac + bytes(sender_ip)
    return eth + arp + b"\x00" * 6 + bytes((192, 168, 86, 1)) + b"\x00" * 18


def dhcp_request(mac=MAC, hostname=b"Office-PC", requested=(192, 168, 86, 43), ciaddr=(0,) * 4):
    head = bytes((1, 1, 6, 0)) + b"\x00" * 8 + bytes(ciaddr) + b"\x00" * 12
    head += mac + b"\x00" * 10 + b"\x00" * 192 + b"\x63\x82\x53\x63"
    opts = bytes((53, 1, 3))
    if hostname is not None:
        opts += bytes((12, len(hostname))) + hostname
    if requested:
        opts += bytes((50, 4)) + bytes(requested)
    return head + opts + b"\xff"


def test_arp_gives_the_senders_mac_and_ip():
    assert core.parse_arp(arp_frame()) == core.Sighting("a4:c1:38:11:22:33", "192.168.86.43")


def test_arp_probe_and_self_assigned_addresses_carry_no_ip():
    assert core.parse_arp(arp_frame(sender_ip=(0, 0, 0, 0))).ip is None
    assert core.parse_arp(arp_frame(sender_ip=(169, 254, 3, 4))).ip is None


def test_arp_ignores_junk():
    assert core.parse_arp(b"") is None
    assert core.parse_arp(arp_frame()[:30]) is None
    assert core.parse_arp(arp_frame(sender_mac=b"\x00" * 6)) is None
    assert core.parse_arp(arp_frame(sender_mac=b"\xff" * 6)) is None
    not_arp = bytearray(arp_frame())
    not_arp[12:14] = b"\x08\x00"
    assert core.parse_arp(bytes(not_arp)) is None


def test_dhcp_request_gives_name_and_requested_address():
    assert core.parse_dhcp(dhcp_request()) == core.Sighting(
        "a4:c1:38:11:22:33", "192.168.86.43", "Office-PC"
    )


def test_dhcp_renewal_uses_the_current_address_and_may_have_no_name():
    s = core.parse_dhcp(dhcp_request(hostname=None, requested=None, ciaddr=(192, 168, 86, 9)))
    assert (s.ip, s.name) == ("192.168.86.9", None)


def test_dhcp_name_is_cleaned_because_the_device_chooses_it():
    s = core.parse_dhcp(dhcp_request(hostname=b"<b>|evil|\n" + b"x" * 80))
    assert "<" not in s.name and "|" not in s.name and "\n" not in s.name
    assert len(s.name) <= 40


def test_dhcp_ignores_replies_and_junk():
    reply = bytearray(dhcp_request())
    reply[0] = 2
    assert core.parse_dhcp(bytes(reply)) is None
    assert core.parse_dhcp(b"\x01" * 100) is None
    assert core.parse_dhcp(dhcp_request()[:-9] + bytes((12, 200))) is not None  # cut-off option


def test_private_addresses_are_recognised():
    assert core.is_private_mac(core.format_mac(PHONE))
    assert not core.is_private_mac(core.format_mac(MAC))


def test_container_interfaces_are_not_the_house():
    assert core.is_internal_interface("docker0")
    assert core.is_internal_interface("veth12ab")
    assert core.is_internal_interface("hassio")
    assert not core.is_internal_interface("end0")
    assert not core.is_internal_interface("wlan0")


def test_learning_is_silent_then_a_stranger_is_new_for_a_day():
    table = core.DeviceTable(now=0)
    assert table.observe(core.Sighting("aa:aa:aa:aa:aa:aa", "192.168.86.2"), now=10)
    assert [d["new"] for d in table.listing(now=20)] == [False]

    later = 24 * HOUR + 5
    assert table.observe(core.Sighting("bb:bb:bb:bb:bb:bb", "192.168.86.3"), now=later)
    rows = table.listing(now=later + 60)
    assert [(r["mac"][:2], r["new"]) for r in rows] == [("bb", True), ("aa", False)]

    assert [r["new"] for r in table.listing(now=later + 25 * HOUR)] == [False, False]


def test_only_real_changes_are_news_but_last_seen_always_moves():
    table = core.DeviceTable(now=0)
    mac = "aa:aa:aa:aa:aa:aa"
    table.observe(core.Sighting(mac, "192.168.86.2"), now=1)
    assert not table.observe(core.Sighting(mac, "192.168.86.2"), now=50)
    assert table.devices[mac]["last_seen"] == 50
    assert table.observe(core.Sighting(mac, "192.168.86.7"), now=60)
    assert table.observe(core.Sighting(mac, None, "Kitchen-Speaker"), now=70)
    # A sighting without an address or name does not erase what is known.
    assert not table.observe(core.Sighting(mac), now=80)
    assert (table.devices[mac]["ip"], table.devices[mac]["name"]) == (
        "192.168.86.7",
        "Kitchen-Speaker",
    )


def test_survives_a_restart_and_forgets_after_two_months():
    table = core.DeviceTable(now=0)
    table.observe(core.Sighting("aa:aa:aa:aa:aa:aa", "192.168.86.2"), now=1)
    again = core.DeviceTable(table.as_dict(), now=999999)
    assert again.created == 0 and "aa:aa:aa:aa:aa:aa" in again.devices
    assert again.active_count(now=2 * HOUR) == 1
    assert again.active_count(now=30 * HOUR) == 0
    again.prune(now=61 * 86400)
    assert again.devices == {}
