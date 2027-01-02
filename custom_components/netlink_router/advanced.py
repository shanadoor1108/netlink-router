"""Addresses, DNS, port forwards, blocking and the Wi-Fi login.

Every change starts with reading the router's own page, sends the form of that
page, and reads it again. A page that looks different is left alone.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import ipaddress
import re
from typing import Any

from .api import (
    WIFI_WAITS,
    ChangeRefused,
    LoginNeeded,
    NetlinkClient,
    NetlinkError,
    _attribute,
    _inputs,
    _mac,
    _packed,
    _token,
    parse_filter,
    parse_networks,
    wifi_form,
)

WAITS = (1, 2, 4, 6)
MOST_FIXED = 10
MOST_BLOCKED = 16
LEASES = ("60", "3600", "86400", "604800")
PROTOCOLS = {"both": 0, "tcp": 1, "udp": 2}
BLOCK_PROTOCOLS = {"any": 0, "both": 1, "tcp": 2, "udp": 3}
DDNS = {
    "noip": ("noipusername", "noippassword"),
    "dyndns": ("dynusername", "dynpassword"),
    "tzo": ("tzoemail", "tzokey"),
    "oray": ("orayusername", "oraypassword"),
    "gnudip": ("gnudipusername", "gnudippassword"),
}
# What the router's own pages accept in these fields.
_PLAIN = re.compile(r"[a-zA-Z0-9%@.,~+=_*&()\[\]:]+")
_USER = re.compile(r"[\w.:@!~#$%^&*()+=?/-]{1,35}", re.A)
_SITE = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")

type Row = tuple[str, list[tuple[str, str | int]]]


@dataclass(slots=True)
class HomeNetwork:
    """The form for the home network, with the values it shows."""

    form: dict[str, str]
    dns: list[str]

    @property
    def network(self) -> ipaddress.IPv4Network:
        """Return the home network."""
        return ipaddress.IPv4Network(
            f"{self.form['uIp']}/{self.form['uMask']}", strict=False
        )

    def address(self, text: str) -> str:
        """Return an address that a device at home can have."""
        try:
            ip = ipaddress.IPv4Address(text.strip())
        except ValueError as err:
            raise ChangeRefused("this is not an address") from err
        net = self.network
        if (
            ip not in net
            or str(ip) == self.form["uIp"]
            or ip in (net.network_address, net.broadcast_address)
        ):
            raise ChangeRefused(f"choose an address in {net}, but not the router's own")
        return str(ip)


def _rows(html: str) -> list[Row]:
    return parse_filter(html).rules


def _whole_row(row: Row) -> str:
    return (
        "d" + "".join(_packed(k) + _packed(v) for k, v in [("name", row[0]), *row[1]])
    ) + "e"


def _ip(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return True


def _ports(text: str) -> tuple[int, int]:
    found = re.fullmatch(r"(\d{1,5})(?:-(\d{1,5}))?", text.strip())
    first = int(found[1]) if found else 0
    last = int(found[2]) if found and found[2] else first
    if not 0 < first <= last < 65536:
        raise ChangeRefused("enter a port such as 8080, or a range such as 8000-8010")
    return first, last


def parse_home_network(html: str) -> HomeNetwork | None:
    """Read the home network. None: not understood, so it must not be sent."""
    boxes = {_attribute(t, "name"): _attribute(t, "value") or "" for t in _inputs(html)}
    script = html[html.rfind("<script") :]

    def said(pattern: str) -> str:
        found = re.search(pattern, script)
        return found[1] if found else ""

    form = {
        "uIp": boxes.get("uIp", ""),
        "uMask": boxes.get("uMask", ""),
        "uDhcpType": said(r"uDhcpType\[(\d)\]\.checked\s*=\s*true"),
        "dhcpRangeStart": boxes.get("dhcpRangeStart", ""),
        "dhcpRangeEnd": boxes.get("dhcpRangeEnd", ""),
        "ipMaskMode": said(r"ipMaskMode\.selectedIndex\s*=\s*([01])") or "0",
        "ulTime": said(r"lease_time\s*=\s*(\d+)"),
        "ipv4landnsmode": said(r'ipv4landnsmode\.value\s*=\s*"?([012])'),
    }
    if form["ipMaskMode"] == "1":
        form["ipMask"] = boxes.get("ipMask", "")
    if (
        form["uDhcpType"] != "1"
        or not form["ipv4landnsmode"]
        or form["ulTime"] not in LEASES
        or not all(
            _ip(form[x]) for x in ("uIp", "uMask", "dhcpRangeStart", "dhcpRangeEnd")
        )
    ):
        return None
    dns = [boxes.get("Ipv4Dns1", ""), boxes.get("Ipv4Dns2", "")]
    static = form["ipv4landnsmode"] == "1"
    return HomeNetwork(
        form, list(dict.fromkeys(x for x in dns if _ip(x))) if static else []
    )


def wifi_key_form(html: str, index: int, key: str) -> tuple[dict[str, str], str]:
    """Fill in the Wi-Fi password form. Only the password is new.

    Also returns the password that the router has now.
    """

    def value(name: str) -> str:
        found = re.findall(
            r"\b_" + name + r"\[0\]\s*=\s*(?:'((?:[^'\\]|\\.)*)'|(\d+))", html
        )
        if not found:
            raise ChangeRefused("the Wi-Fi page is different from the known one")
        return re.sub(r"\\(.)", r"\1", found[-1][0]) or found[-1][1]

    boxes = {_attribute(t, "name"): t for t in _inputs(html)}
    if _attribute(boxes.get("wlan_idx", ""), "value") != str(index):
        raise ChangeRefused("the router opened another Wi-Fi")
    how, mixed_n = value("encrypt"), value("wlan_isNmode") == "1"
    if (
        how not in ("2", "4", "6")
        or value("wpaAuth") != "2"
        or value("enable1X") != "0"
        or value("wpaPSKFormat") != "0"
    ):
        raise ChangeRefused("this Wi-Fi is protected in an unknown way")
    first, second = int(value("uCipher")), int(value("wpa2uCipher"))
    ticked = {
        "ciphersuite_t": bool(first & 1) and not (how == "4" and mixed_n),
        "ciphersuite_a": bool(first & 2) and not (how == "2" and mixed_n),
        "wpa2ciphersuite_t": bool(second & 1) and not (how != "6" and mixed_n),
        "wpa2ciphersuite_a": bool(second & 2),
    }
    if (how != "4" and not (ticked["ciphersuite_t"] or ticked["ciphersuite_a"])) or (
        how != "2" and not (ticked["wpa2ciphersuite_t"] or ticked["wpa2ciphersuite_a"])
    ):
        raise ChangeRefused("the router does not show how this Wi-Fi is protected")
    length = int(value("wepLen")) or 1
    form = int(value("wepKeyFormat")) + 1
    return {
        "wlanDisabled": "OFF",
        "isNmode": value("wlan_isNmode"),
        "wpaSSID": "0",
        "security_method": how,
        "auth_type": ("open", "shared", "both")[min(int(value("wepAuth")), 2)],
        "wepEnabled": "ON",
        "length0": str(length),
        "format0": str(form),
        "key0": "*" * {(1, 1): 5, (1, 2): 10, (2, 1): 13}.get((length, form), 26),
        "wpaAuth": "psk",
        "dotIEEE80211W": value("dotIEEE80211W"),
        "sha256": value("sha256"),
        **{name: "1" for name, on in ticked.items() if on},
        "gk_rekey": value("wpaGroupRekeyTime"),
        "pskFormat": "0",
        "pskValue": key,
        "wapiPskFormat": "0",
        "wapiPskValue": "",
        "wepKeyLen": "wep64" if length == 1 else "wep128",
        "radiusIP": value("rsIpAddr"),
        "radiusPort": value("rsPort"),
        "radiusPass": value("rsPassword"),
        "wapiASIP": "0.0.0.0",
        "wlan_idx": str(index),
        "submit-url": "/admin/wlwpa.asp",
        "save": "Apply Changes",
        "csrftoken": _token(html),
    }, value("wpaPSK")


class NetlinkAdvanced(NetlinkClient):
    """The client with everything that a person can change."""

    async def _must(self, path: str, mark: str) -> str:
        """Return a page, and tell a missing page from an ended login."""
        try:
            return await self._page(path, mark)
        except LoginNeeded:
            await self._page("status_device_basic_info.asp", "Firmware Version")
            raise ChangeRefused("this router does not have this setting") from None

    async def _form(
        self, page: str, mark: str, path: str, fields: dict[str, str]
    ) -> None:
        """Open a page and send its form."""
        html = await self._must(page, mark)
        await self._send(f"boaform/{path}", page, {**fields, "csrftoken": _token(html)})

    async def _until(self, page: str, mark: str, done: Callable[[str], bool]) -> None:
        """Read a page until it shows the change."""
        for seconds in WAITS:
            await asyncio.sleep(seconds)
            try:
                if done(await self._page(page, mark)):
                    return
            except LoginNeeded:
                raise
            except NetlinkError:
                continue
        raise ChangeRefused("the router does not show the change yet")

    async def _home(self) -> HomeNetwork:
        home = parse_home_network(await self._must("net_dhcpd.asp", "formDhcpServer"))
        if home is None:
            raise ChangeRefused("the network page is different from the known one")
        return home

    async def overview(self) -> dict[str, Any]:
        """Return the lists that the actions change. No passwords."""
        async with self._lock:
            await self._page("status_device_basic_info.asp", "Firmware Version")
            net = await self._soft("net_dhcpd.asp", "formDhcpServer")
            fixed = await self._soft("net_mopreipaddr.asp", "formMacAddrBase")
            nat = await self._soft("app_nat_vrtsvr_cfg.asp", "formVrtsrv")
            ddns = await self._soft("app_ddns_show.asp", "formDDNS")
            ips = await self._soft("secu_portfilter_blk.asp", "formPortFilterBlack")
            sites = await self._soft("secu_urlfilter_cfg.asp", "formURL")
        home = parse_home_network(net) if net else None
        names = {v: k for k, v in PROTOCOLS.items()}

        def rows(html: str | None) -> list[dict[str, Any]]:
            return [dict(values) for _, values in _rows(html or "")]

        return {
            "network": str(home.network) if home else None,
            "dns_servers": home.dns if home else None,
            "fixed_addresses": [
                {"mac": _mac(str(x.get("macAddr_Dhcp"))), "ip": x.get("ipAddr_Dhcp")}
                for x in rows(fixed)
            ],
            "port_forwards": [
                {
                    "name": x.get("svrName"),
                    "port": _port_text(x.get("wanStartPort"), x.get("wanEndPort")),
                    "protocol": names.get(int(x.get("protoType", -1))),
                    "ip": x.get("serverIp"),
                    "to_port": x.get("lanPort"),
                    "on": str(x.get("enable")) == "1",
                }
                for x in rows(nat)
            ],
            "dynamic_dns": [
                {"hostname": x.get("hostname"), "service": x.get("provider")}
                for x in rows(ddns)
            ],
            "blocked_addresses": [
                {
                    "name": x.get("filterName"),
                    "ip": x.get("sipStart") or None,
                    "port": _port_text(x.get("dportStart"), x.get("dportEnd")),
                }
                for x in rows(ips)
            ],
            "blocked_websites": [x.get("url") for x in rows(sites)],
        }

    async def set_dns(self, servers: list[str]) -> None:
        """Set one or two DNS servers. None: the router asks the provider."""
        servers = list(dict.fromkeys(x.strip() for x in servers if x.strip()))
        if len(servers) > 2 or any(
            not _ip(x) or re.match(r"(0|127)\.|.*\.(0|255)$", x) for x in servers
        ):
            raise ChangeRefused("enter one or two addresses, such as 1.1.1.1")
        page, mark = "net_dhcpd.asp", "formDhcpServer"
        async with self._lock:
            home = await self._home()
            if home.dns == servers and (servers or home.form["ipv4landnsmode"] == "0"):
                return
            fields = {**home.form, "ipv4landnsmode": "1" if servers else "0"}
            if servers:
                fields |= {"Ipv4Dns1": servers[0], "Ipv4Dns2": servers[-1]}
            fields["submit-url"] = ""
            await self._form(page, mark, "formDhcpServer", fields)

            def done(html: str) -> bool:
                now = parse_home_network(html)
                return (
                    now is not None
                    and now.dns == servers
                    and now.form["ipv4landnsmode"] == fields["ipv4landnsmode"]
                )

            await self._until(page, mark, done)

    async def add_fixed_address(self, mac: str, ip: str) -> None:
        """Give a device always the same address."""
        page, mark = "net_mopreipaddr.asp", "formMacAddrBase"
        if (clean := _mac(mac)) is None:
            raise ChangeRefused("enter a MAC address such as 02:00:00:00:00:01")
        async with self._lock:
            ip = (await self._home()).address(ip)
            known = _fixed(await self._must(page, mark))
            if (clean, ip) in known:
                return
            if len(known) >= MOST_FIXED:
                raise ChangeRefused(f"the router keeps {MOST_FIXED} at most")
            if any(clean == m or ip == i for m, i in known):
                raise ChangeRefused("this device or address is already on the list")
            await self._form(
                "net_addbindmac.asp",
                mark,
                "formMacAddrBase",
                {
                    "macAddr_Dhcp": clean.replace(":", "-"),
                    "ipAddr_Dhcp": ip,
                    "action": "sv",
                    "submit-url": f"/{page}",
                },
            )
            await self._until(page, mark, lambda html: (clean, ip) in _fixed(html))

    async def remove_fixed_address(self, mac: str) -> None:
        """Let the router choose the address of a device again."""
        page, mark = "net_mopreipaddr.asp", "formMacAddrBase"
        clean = _mac(mac)
        async with self._lock:
            rows = [dict(v) for _, v in _rows(await self._must(page, mark))]
            row = next(
                (
                    x
                    for x in rows
                    if clean and _mac(str(x.get("macAddr_Dhcp"))) == clean
                ),
                None,
            )
            if row is None:
                raise ChangeRefused("this device has no fixed address")
            await self._form(
                page,
                mark,
                "formMacAddrBase",
                {
                    "macAddr_Dhcp": str(row["macAddr_Dhcp"]),
                    "ipAddr_Dhcp": str(row["ipAddr_Dhcp"]),
                    "action": "rm",
                    "submit-url": "",
                },
            )
            await self._until(
                page, mark, lambda html: all(m != clean for m, _ in _fixed(html))
            )

    async def add_port_forward(
        self, name: str, port: str, protocol: str, ip: str, to_port: int | None
    ) -> None:
        """Open a port from the internet to one device."""
        page, mark = "app_nat_vrtsvr_cfg.asp", "formVrtsrv"
        add = "app_nat_vrtsvr_add.asp"
        first, last = _ports(port)
        kind = PROTOCOLS[protocol]
        label = re.sub(r"[^a-zA-Z0-9.]+", "_", name).strip("_")[:30] or f"Port_{first}"
        async with self._lock:
            ip = (await self._home()).address(ip)
            for row in _forwards(await self._must(page, mark)):
                other = int(row.get("protoType", 0))
                if (
                    first <= int(row["wanEndPort"])
                    and last >= int(row["wanStartPort"])
                    and (not kind or not other or kind == other)
                ):
                    raise ChangeRefused(f"this port already goes to {row['serverIp']}")
            free = re.findall(r"numToConfig\s*=\s*(\d+)", await self._must(add, mark))
            if free and free[-1] == "0":
                raise ChangeRefused("the router's list of port forwards is full")
            values: list[tuple[str, str | int]] = [
                ("svrName", label),
                ("wanStartPort", first),
                ("wanEndPort", last),
                ("protoType", kind),
                ("lanPort", to_port or first),
                ("serverIp", ip),
                ("enable", "1"),
                ("remotehost", ""),
            ]
            await self._form(
                add,
                mark,
                "admin/formVrtsrv",
                {
                    "action": "add",
                    "bcdata": f"l{_whole_row(('', values))}e",
                    "submit-url": f"/{page}",
                },
            )
            await self._until(
                page,
                mark,
                lambda html: any(
                    (int(x["wanStartPort"]), x["serverIp"]) == (first, ip)
                    for x in _forwards(html)
                ),
            )

    async def remove_port_forward(self, port: str, protocol: str | None = None) -> None:
        """Close a port again."""
        page, mark = "app_nat_vrtsvr_cfg.asp", "formVrtsrv"
        first, last = _ports(port)

        def same(row: Row) -> bool:
            x = dict(row[1])
            return (int(x["wanStartPort"]), int(x["wanEndPort"])) == (first, last) and (
                protocol is None or int(x.get("protoType", -1)) == PROTOCOLS[protocol]
            )

        def found(html: str) -> list[Row]:
            return [r for r in _rows(html) if "wanStartPort" in dict(r[1]) and same(r)]

        async with self._lock:
            rows = found(await self._must(page, mark))
            if not rows:
                raise ChangeRefused("this port is not forwarded")
            await self._form(
                page,
                mark,
                "admin/formVrtsrv",
                {
                    "action": "delete",
                    "bcdata": f"l{''.join(map(_whole_row, rows))}e",
                    "submit-url": "",
                },
            )
            await self._until(page, mark, lambda html: not found(html))

    async def add_dynamic_dns(
        self, service: str, hostname: str, username: str, password: str
    ) -> None:
        """Let the router keep a name pointed at this home."""
        page, mark, add = "app_ddns_show.asp", "formDDNS", "app_ddns_add.asp"
        if not re.fullmatch(r"[a-zA-Z0-9.-]{1,32}", hostname):
            raise ChangeRefused("the router takes names of up to 32 letters")
        if (
            not _USER.fullmatch(username)
            or not _PLAIN.fullmatch(password)
            or len(password) > 32
        ):
            raise ChangeRefused(
                "the router does not take this username or password. It allows "
                "32 letters, numbers and the signs % @ . , ~ + = _ * & ( ) [ ] :"
            )

        def names(html: str) -> list[str | int]:
            return [dict(v).get("hostname", "") for _, v in _rows(html)]

        async with self._lock:
            if hostname in names(await self._must(page, mark)):
                raise ChangeRefused("this name is already on the router")
            link = re.search(
                r'push\(new it_nr\("[^"]*INTERNET[^"]*"[^\n]*?"ifIndex",\s*(\d+)',
                await self._must(add, mark),
            )
            if not link:
                raise ChangeRefused("the router did not show its internet connection")
            user, key = DDNS[service]
            await self._form(
                add,
                mark,
                "admin/formDDNS",
                {
                    "provider": service,
                    "hostname": hostname,
                    "ifname": link[1],
                    **{name: "" for pair in DDNS.values() for name in pair},
                    user: username,
                    key: password,
                    "action": "ad",
                    "submit-url": f"/{page}",
                },
            )
            await self._until(page, mark, lambda html: hostname in names(html))

    async def remove_dynamic_dns(self, hostname: str) -> None:
        """Remove a Dynamic DNS name from the router."""
        page, mark = "app_ddns_show.asp", "formDDNS"

        def found(html: str) -> list[Row]:
            return [r for r in _rows(html) if dict(r[1]).get("hostname") == hostname]

        async with self._lock:
            html = await self._must(page, mark)
            if not (rows := found(html)):
                raise ChangeRefused("this name is not on the router")
            on = bool(re.search(r"ddnsEnable\s*=\s*true", html))
            await self._form(
                page,
                mark,
                "admin/formDDNS",
                {
                    **({"ddnsEnable": "on"} if on else {}),
                    "action": "rm",
                    "bcdata": f"l{''.join(map(_whole_row, rows))}e",
                    "submit-url": "",
                },
            )
            await self._until(page, mark, lambda html: not found(html))

    async def set_dynamic_dns(self, on: bool) -> None:
        """Turn Dynamic DNS on or off."""
        page, mark = "app_ddns_show.asp", "formDDNS"
        async with self._lock:
            await self._form(
                page,
                mark,
                "admin/formDDNS",
                {
                    **({"ddnsEnable": "on"} if on else {}),
                    "action": "sw",
                    "bcdata": "le",
                    "submit-url": "",
                },
            )

    async def _switch_addresses(self, on: bool) -> None:
        page, mark = "secu_portfilter_cfg.asp", "formPortFilter"
        html = await self._must(page, mark)
        if on and re.search(r"whtflag\s*=\s*true", html):
            raise ChangeRefused("the router uses its white list, which is not touched")
        await self._form(
            page,
            mark,
            "admin/formPortFilter",
            {
                "ipfilterEnable": "on" if on else "off",
                "action": "sw",
                "submit-url": "",
            },
        )

    async def set_address_blocking(self, on: bool) -> None:
        """Use the list of blocked addresses, or not."""
        async with self._lock:
            await self._switch_addresses(on)

    async def block_address(self, ip: str, protocol: str, port: str | None) -> None:
        """Stop an address from using the internet, and turn the blocking on."""
        page, mark = "secu_portfilter_blk.asp", "formPortFilterBlack"
        kind = BLOCK_PROTOCOLS[protocol]
        if bool(kind) != bool(port):
            raise ChangeRefused(
                "a port needs TCP, UDP or both, and the other way round"
            )
        first, last = _ports(port) if port else (0, 0)
        async with self._lock:
            ip = (await self._home()).address(ip)
            main = await self._must("secu_portfilter_cfg.asp", "formPortFilter")
            if re.search(r"whtflag\s*=\s*true", main):
                raise ChangeRefused("the router uses its white list")
            name = _block_name(ip, kind, first)
            known = _blocks(await self._must(page, mark))
            if name not in known:
                if len(known) >= MOST_BLOCKED:
                    raise ChangeRefused(f"the router keeps {MOST_BLOCKED} at most")
                empty = (
                    "smask dipStart dipEnd dmask sip6Start sip6End sip6PrefixLen "
                    "dip6Start dip6End dip6PrefixLen sportStart sportEnd"
                )
                await self._form(
                    "secu_portfilter_blkadd.asp",
                    mark,
                    "admin/formPortFilterBlack",
                    {
                        "filterName": name,
                        "IpProtocolType": "1",
                        "protoType": str(kind),
                        "protoTypeV6": "5",
                        "sipStart": ip,
                        "sipEnd": ip,
                        **dict.fromkeys(empty.split(), ""),
                        "dportStart": str(first) if port else "",
                        "dportEnd": str(last) if port else "",
                        "action": "ad",
                        "submit-url": f"/{page}",
                    },
                )
                await self._until(page, mark, lambda html: name in _blocks(html))
            if not re.search(r"ipfilterEnable\s*=\s*true", main):
                await self._switch_addresses(True)
                await self._until(
                    "secu_portfilter_cfg.asp",
                    "formPortFilter",
                    lambda html: bool(re.search(r"ipfilterEnable\s*=\s*true", html)),
                )

    async def unblock_address(self, ip: str) -> None:
        """Remove every block of one address."""
        page, mark = "secu_portfilter_blk.asp", "formPortFilterBlack"

        def found(html: str) -> list[str]:
            return [n for n, start in _blocks(html).items() if start == ip.strip()]

        async with self._lock:
            names = found(await self._must(page, mark))
            if not names:
                raise ChangeRefused("this address is not blocked")
            packed = "".join(f"d{_packed('filterName')}{_packed(n)}e" for n in names)
            await self._form(
                page,
                mark,
                "admin/formPortFilterBlack",
                {"action": "rm", "bcdata": f"l{packed}e", "submit-url": ""},
            )
            await self._until(page, mark, lambda html: not found(html))

    async def _switch_websites(self, on: bool) -> None:
        page, mark = "secu_urlfilter_cfg.asp", "formURL"

        async def send(value: bool) -> None:
            await self._form(
                page,
                mark,
                "admin/formURL",
                {
                    "urlfilterEnble": "on" if value else "off",
                    **({} if value else {"urlFilterMode": "off"}),
                    "action": "sw",
                    "bcdata": "le",
                    "submit-url": "",
                },
            )

        await send(on)
        if not on:
            return
        # In white list mode only the listed websites would open.
        await asyncio.sleep(1)
        if not re.search(r"urlFilterMode\s*=\s*false", await self._must(page, mark)):
            await send(False)
            raise ChangeRefused(
                "the router went into Whitelist mode, so it was turned off again"
            )

    async def set_website_blocking(self, on: bool) -> None:
        """Use the list of blocked websites, or not."""
        async with self._lock:
            await self._switch_websites(on)

    async def block_website(self, website: str) -> None:
        """Block a website for everyone at home, and turn the blocking on."""
        page, mark = "secu_urlfilter_cfg.asp", "formURL"
        site = re.sub(r"^https?://", "", website.strip().lower())
        site = re.split(r"[/?#:]", site.removeprefix("www."))[0]
        if not _SITE.fullmatch(site) or len(site) > 99:
            raise ChangeRefused("enter a website such as example.com")
        async with self._lock:
            html = await self._must(page, mark)
            if not re.search(r"urlFilterMode\s*=\s*false", html):
                raise ChangeRefused("the router's website list is in Whitelist mode")
            if site not in _sites(html):
                await self._form(
                    "secu_urlfilter_add.asp",
                    mark,
                    "admin/formURL",
                    {"url": site, "action": "ad", "submit-url": f"/{page}"},
                )
                await self._until(page, mark, lambda html: site in _sites(html))
            if not re.search(r"urlfilterEnble\s*=\s*true", html):
                await self._switch_websites(True)

    async def unblock_website(self, website: str) -> None:
        """Open a website again."""
        page, mark = "secu_urlfilter_cfg.asp", "formURL"
        site = website.strip().lower()
        async with self._lock:
            html = await self._must(page, mark)
            if site not in (known := _sites(html)):
                raise ChangeRefused("this website is not blocked")
            on = bool(re.search(r"urlfilterEnble\s*=\s*true", html))
            await self._form(
                page,
                mark,
                "admin/formURL",
                {
                    "urlfilterEnble": "on" if on else "off",
                    **({"urlFilterMode": "off"} if on else {}),
                    "action": "rm",
                    "bcdata": f"ld{_packed('idx')}{_packed(known.index(site))}ee",
                    "submit-url": "",
                },
            )
            await self._until(page, mark, lambda html: site not in _sites(html))

    async def set_daily_restart(self, on: bool) -> None:
        """Let the router restart itself every day, at the time it already has."""
        page, mark = "sys_schedule.asp", "formSysSchedule"
        async with self._lock:
            html = await self._must(page, mark)

            def value(name: str) -> str:
                found = re.search(rf"var _{name}\s*=\s*(\d+)", html)
                return found[1] if found else "0"

            hour, minute = value("hour"), value("minute")
            if on and hour == minute == "0":
                hour = "4"
            days = ("mon", "tue", "wen", "thr", "fri", "sat", "sun")
            await self._form(
                page,
                mark,
                "admin/formSysSchedule",
                {
                    **({d: str(i) for i, d in enumerate(days, 1)} if on else {}),
                    "hour": hour,
                    "minute": minute,
                    "action": "set",
                    "submit-url": f"/{page}",
                    "day": "254" if on else "0",
                },
            )

    async def set_wifi_login(
        self, band: str, name: str | None, password: str | None
    ) -> None:
        """Change the name or the password of one Wi-Fi."""
        if name is not None and not re.fullmatch(r"[\x20-\x7e]{1,32}", name.strip()):
            raise ChangeRefused("a Wi-Fi name has 1 to 32 plain letters or signs")
        if password is not None and not re.fullmatch(r"[\x20-\x7e]{8,63}", password):
            raise ChangeRefused("a Wi-Fi password has 8 to 63 plain letters or signs")
        async with self._lock:
            status = await self._page("status_wlan_info_11n.asp", "RSSI")
            network = parse_networks(status).get(band)
            if network is None or not network.on:
                raise ChangeRefused("this Wi-Fi is off")
            if password is not None:
                await self._set_wifi_password(network.index, password)
            if name is not None and name.strip() != network.name:
                await self._set_wifi_name(band, network.index, name.strip())

    async def _open_wifi(self, page: str, mark: str, index: int) -> str:
        """Open a Wi-Fi page for one of the two bands."""
        await self._request(
            f"boaform/formWlanRedirect?redirect-url=/{page}&wlan_idx={index}"
        )
        return await self._must(page, mark)

    async def _slow_send(self, path: str, page: str, fields: dict[str, str]) -> None:
        try:
            await self._send(path, page, fields)
        except LoginNeeded, ChangeRefused:
            raise
        except NetlinkError:
            pass  # The Wi-Fi starts again, so the answer can be late.

    async def _set_wifi_password(self, index: int, password: str) -> None:
        page, mark = "wlwpa.asp", "formWlEncrypt"
        fields, now = wifi_key_form(
            await self._open_wifi(page, mark, index), index, password
        )
        if now == password:
            return
        await self._slow_send("boaform/admin/formWlEncrypt", page, fields)
        for seconds in WIFI_WAITS:
            await asyncio.sleep(seconds)
            try:
                html = await self._open_wifi(page, mark, index)
            except LoginNeeded, ChangeRefused:
                raise
            except NetlinkError:
                continue
            if wifi_key_form(html, index, password)[1] == password:
                return
        raise ChangeRefused("the router does not show the change yet")

    async def _set_wifi_name(self, band: str, index: int, name: str) -> None:
        page = "wlbasic.asp"
        html = await self._open_wifi(page, "formWlanSetup", index)
        fields = {**wifi_form(html, index, True), "ssid": name}
        await self._slow_send("boaform/admin/formWlanSetup", page, fields)

        def done(html: str) -> bool:
            now = parse_networks(html).get(band)
            return now is not None and now.name == name

        await self._until("status_wlan_info_11n.asp", "RSSI", done)


def _port_text(first: str | int | None, last: str | int | None) -> str | None:
    if not first or str(first) == "0":
        return None
    return str(first) if not last or str(last) == str(first) else f"{first}-{last}"


def _fixed(html: str) -> list[tuple[str | None, str]]:
    rows = [dict(v) for _, v in _rows(html)]
    return [
        (_mac(str(x["macAddr_Dhcp"])), str(x.get("ipAddr_Dhcp", "")))
        for x in rows
        if "macAddr_Dhcp" in x
    ]


def _forwards(html: str) -> list[dict[str, str | int]]:
    return [x for _, v in _rows(html) if "wanStartPort" in (x := dict(v))]


def _blocks(html: str) -> dict[str, str]:
    rows = [dict(v) for _, v in _rows(html)]
    return {str(x["filterName"]): str(x.get("sipStart", "")) for x in rows}


def _sites(html: str) -> list[str]:
    return [str(dict(v).get("url", "")) for _, v in _rows(html)]


def _block_name(ip: str, kind: int, port: int) -> str:
    """Return the same name as My Network, so both show one list."""
    ending = ".".join(ip.split(".")[2:])
    return f"mn_{ending}" + (f"_{'btu'[kind - 1]}{port}" if kind else "")
