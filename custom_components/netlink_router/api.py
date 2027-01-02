"""Read a Netlink fibre router (HGU) through its own web pages.

The login page of the router shows a code. A person types it, or allows this client
to fill it in for a router of their own (off at first). The router remembers a login
by address, so a login is needed again only after the router ends it.

Reading never changes anything. The methods that change a setting fill in the same
forms as the router's own pages.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from html import unescape
import ipaddress
import re
import time

import aiohttp

TIMEOUT = aiohttp.ClientTimeout(total=20)
FORM_LIFETIME = 600
WIFI_WAITS = (2, 5, 8, 10)

_LOGIN_FORM = re.compile(r"/boaform/admin/formLogin", re.I)
_TAG = re.compile(r"<[^>]*>")
_ROW = re.compile(r'<tr class="tbl_body">.*?</tr>', re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_HEADED = re.compile(
    r"<th[^<]*?(?:>|(?=\s[A-Z]))\s*([A-Z][^<>]*?)\s*</th>\s*<td[^>]*>(.*?)</td>", re.S
)
_PORT = re.compile(r"Port_(\d+)\s*(?:<[^>]*>\s*)+(\w+)\s*(?:<[^>]*>\s*)+(\d+\s*M)?")


class NetlinkError(Exception):
    """The router can't be reached, or answers in an unknown way."""


class NotNetlink(NetlinkError):
    """The address does not show the login page of a Netlink."""


class LoginNeeded(NetlinkError):
    """The router asks for its login and code."""


class LoginRefused(NetlinkError):
    """The router did not accept the username, password or code."""


class ChangeRefused(NetlinkError):
    """A setting can't be changed, or the router did not take it over."""


class CodeTooOld(NetlinkError):
    """The login page was opened too long ago. A new code is needed."""


def _clock() -> float:
    return time.monotonic()


@dataclass(slots=True)
class LoginForm:
    """The login page that is waiting for its code."""

    code: str
    token: str
    opened: float = field(default_factory=_clock)


@dataclass(slots=True)
class DeviceInfo:
    """What the router says about itself."""

    model: str
    serial: str
    hardware: str
    firmware: str


@dataclass(slots=True)
class Port:
    """One LAN port."""

    connected: bool
    speed: int | None


@dataclass(slots=True)
class WifiNetwork:
    """One Wi-Fi network."""

    name: str
    band: str
    channel: str | None
    on: bool
    index: int = 0


@dataclass(slots=True)
class WifiClient:
    """One device on the Wi-Fi."""

    mac: str
    signal: int
    name: str | None
    ip: str | None


@dataclass(slots=True)
class RouterData:
    """One reading of the router."""

    fibre_connected: bool
    received_power: float | None
    sent_power: float | None
    temperature: float | None
    voltage: float | None
    laser_current: float | None
    errors: int | None
    lost_frames: int | None
    received_bytes: int | None
    sent_bytes: int | None
    internet: bool | None
    ip_address: str | None
    ports: dict[int, Port]
    networks: dict[str, WifiNetwork]
    clients: dict[str, WifiClient]
    read_at: float = field(default_factory=time.monotonic)


def home_address(host: str) -> str | None:
    """Return the address if it is on a home network, otherwise None.

    The router has no encrypted page, so a password must never leave the home.
    """
    address, _, port = host.strip().removeprefix("http://").rstrip("/").partition(":")
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return None
    if port and not (port.isdigit() and 0 < int(port) < 65536):
        return None
    if not ip.is_private or ip.is_unspecified or ip.is_link_local or ip.is_reserved:
        return None
    return f"{ip}:{int(port)}" if port else str(ip)


def _text(html: str) -> str:
    return " ".join(unescape(_TAG.sub(" ", html)).split())


def _number(value: str | None) -> float | None:
    found = re.search(r"-?\d+(?:\.\d+)?", value or "")
    return float(found[0]) if found else None


def _whole(value: str | None) -> int | None:
    number = _number(value)
    return None if number is None else int(number)


def _mac(value: str | None) -> str | None:
    digits = re.sub(r"[^0-9a-f]", "", (value or "").lower())
    return ":".join(re.findall("..", digits)) if len(digits) == 12 else None


def _headed(html: str) -> dict[str, str]:
    return {_text(m[1]): _text(m[2]) for m in _HEADED.finditer(html)}


def _items(html: str, name: str) -> list[dict[str, str]]:
    """Read the lists that the router writes as name.push(new it_nr(...))."""
    rows = re.findall(name + r"\.push\(new it_nr\((.*?)\)\);", html, re.S)
    return [
        {
            m[1]: _text(m[2] if m[2] is not None else m[3])
            for m in re.finditer(r'new it\("(\w+)",\s*(?:"([^"]*)"|(-?[\d.]+))\)', row)
        }
        for row in rows
    ]


def parse_login(html: str) -> LoginForm:
    """Read the code and the hidden token of the login page."""
    if not _LOGIN_FORM.search(html):
        raise NotNetlink("no Netlink login page")
    token = re.search(
        r"""name=['"]?csrftoken['"]?[^>]*value=['"]([^'"]*)['"]""", html, re.I
    )
    if re.search(r'verificationenable\s*=\s*"0"', html):
        code = ""
    else:
        shown = re.search(
            r"""getElementById\(['"]check_code['"]\)\.value\s*=\s*['"]([^'"]{1,12})['"]""",
            html,
        )
        if not shown:
            raise NotNetlink("the code is shown in an unknown way")
        code = shown[1]
    return LoginForm(code=code, token=token[1] if token else "")


def parse_info(html: str) -> DeviceInfo:
    """Read the page about the router itself."""
    cells = _headed(html)
    return DeviceInfo(
        model=cells.get("Device model", ""),
        serial=cells.get("Device SN", ""),
        hardware=cells.get("Hardware Version", ""),
        firmware=cells.get("Firmware Version", ""),
    )


def parse_ports(html: str) -> dict[int, Port]:
    """Read which LAN ports have a cable."""
    return {
        int(m[1]): Port(
            connected=m[2].lower() == "up",
            speed=_whole(m[3]) if m[2].lower() == "up" else None,
        )
        for m in _PORT.finditer(html)
    }


def parse_networks(html: str) -> dict[str, WifiNetwork]:
    """Read the names, bands and channels of the Wi-Fi networks."""

    def value(name: str, index: int) -> str | None:
        found = re.findall(
            name + r"\[" + str(index) + r"\]\s*=\s*(?:'((?:[^'\\]|\\.)*)'|(\d+))", html
        )
        return (found[-1][0] or found[-1][1]) if found else None

    networks = {}
    for index in (0, 1):
        band = {"1": "2.4 GHz", "2": "5 GHz"}.get(value("Band2G5GSupport", index) or "")
        off = value("wlanDisabled", index)
        if band is None or off is None:
            continue
        networks[band] = WifiNetwork(
            name=unescape(value("ssid_drv", index) or "") or band,
            band=band,
            channel=value("channel_drv", index) if off == "0" else None,
            on=off == "0",
            index=index,
        )
    return networks


def parse_clients(wifi: str, lan: str) -> dict[str, WifiClient]:
    """Read the devices on the Wi-Fi, with the names from the address list."""
    known = {_mac(c.get("macAddr")): c for c in _items(lan, "clts")}
    clients = {}
    for row in _ROW.findall(wifi):
        cells = [_text(c) for c in _CELL.findall(row)]
        if len(cells) < 5 or not re.fullmatch(r"-?\d+", cells[4]):
            continue
        if (mac := _mac(cells[0])) is None:
            continue
        lease = known.get(mac, {})
        name = lease.get("devname", "")
        if re.fullmatch(r"(?:wlan|eth|br|usb)\d*|unknown", name, re.I):
            name = ""
        clients[mac] = WifiClient(
            mac=mac,
            signal=int(cells[4]),
            name=name or None,
            ip=lease.get("ipAddr") or None,
        )
    return clients


@dataclass(slots=True)
class MacFilter:
    """The router's own list of blocked devices."""

    on: bool
    black_list: bool
    rules: list[tuple[str, list[tuple[str, str | int]]]]

    @property
    def usable(self) -> bool:
        """Only a black list is safe. An empty white list locks everybody out."""
        return self.on and self.black_list

    def of(self, mac: str) -> list[tuple[str, list[tuple[str, str | int]]]]:
        """Return the rules of one device."""
        return [r for r in self.rules if _mac(str(dict(r[1]).get("mac", ""))) == mac]


@dataclass(slots=True)
class Settings:
    """Settings that can be changed. None: this router does not show it."""

    upnp: bool | None = None
    attack_protection: bool | None = None
    firewall_high: bool | None = None
    mac_filter: MacFilter | None = None
    daily_restart: bool | None = None
    dynamic_dns: bool | None = None
    address_blocking: bool | None = None
    website_blocking: bool | None = None


def _attribute(tag: str, name: str) -> str | None:
    found = re.search(
        r"\s" + name + r"""\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]*))""", tag, re.I
    )
    if not found:
        return None
    return unescape(next((x for x in found.groups() if x is not None), ""))


def _token(html: str) -> str:
    found = re.search(
        r"""name=['"]?csrftoken['"]?[^>]*value=['"]([^'"]*)['"]""", html, re.I
    )
    return found[1] if found else ""


def _inputs(html: str) -> list[str]:
    return re.findall(r"<input\b[^>]*>", html, re.I)


def _checked(tag: str) -> bool:
    return bool(re.search(r"\schecked\b", tag, re.I))


def parse_filter(html: str) -> MacFilter:
    """Read the list of blocked devices."""
    rules = [
        (
            m[1],
            [
                (x[1], x[2] if x[2] is not None else int(x[3]))
                for x in re.finditer(
                    r'new it\("(\w+)",\s*(?:"([^"]*)"|(-?\d+))\)', m[2]
                )
            ],
        )
        for m in re.finditer(
            r'push\(new it_nr\("([^"]*)"'
            r'((?:,\s*new it\("\w+",\s*(?:"[^"]*"|-?\d+)\))*)\)\)',
            html,
        )
    ]
    return MacFilter(
        on=bool(re.search(r"macFilterEnble\s*=\s*true", html)),
        black_list=bool(re.search(r"macFilterMode\s*=\s*false", html)),
        rules=rules,
    )


def _packed(value: str | int) -> str:
    return f"i{value}e" if isinstance(value, int) else f"{len(value)}:{value}"


def wifi_form(html: str, index: int, on: bool) -> dict[str, str]:
    """Fill in the Wi-Fi form with the values it shows, as the router's page does."""
    script = html[html.rfind("<script") :]
    boxes = {_attribute(t, "name"): t for t in _inputs(html)}

    def value(name: str) -> str:
        return _attribute(boxes.get(name, ""), "value") or ""

    def set_by_script(name: str, how: str) -> str | None:
        found = re.search(rf'wlanSetup\.{name}\.{how}\s*=\s*"?(\d+)', script)
        return found[1] if found else None

    picks: dict[str, str] = {}
    for head, body in re.findall(r"<select\b([^>]*)>(.*?)</select>", html, re.S | re.I):
        name = _attribute(f" {head}", "name") or ""
        options = [
            (
                _attribute(f" {o}", "value") or "",
                bool(re.search(r"\bselected\b", o, re.I)),
            )
            for o in re.findall(r"<option\b([^>]*)>", body, re.I)
        ]
        chosen = set_by_script(name, "value")
        if chosen is None and (at := set_by_script(name, "selectedIndex")) is not None:
            chosen = options[int(at)][0] if int(at) < len(options) else None
        if chosen is None:
            first = options[0][0] if options else ""
            chosen = next((v for v, picked in options if picked), first)
        picks[name] = chosen
    channels = re.findall(r"defaultChan\s*=\s*(\d+)", html)
    ssid, band = value("ssid"), picks.get("band", "")
    if value("wlan_idx") != str(index):
        raise ChangeRefused("the router opened another Wi-Fi")
    # Without these the Wi-Fi could not be turned on again in the same way.
    if (
        not re.fullmatch(r"[\x20-\x7e]+", ssid)
        or not band.isdigit()
        or not channels
        or not picks.get("regdomain_demo")
    ):
        raise ChangeRefused("the Wi-Fi page is different from the known one")
    channel = channels[-1]
    limit = {
        "wl_limitstanum": picks.get("wl_limitstanum") or "0",
        "wl_stanum": value("wl_stanum"),
    }
    same = {
        "submit-url": value("submit-url") or "/admin/wlbasic.asp",
        "save": "Apply Changes",
    }
    tail = {
        "wlan_idx": str(index),
        "Band2G5GSupport": value("Band2G5GSupport"),
        "wlanBand2G5GSelect": value("wlanBand2G5GSelect"),
        "dfs_enable": value("dfs_enable"),
        "csrftoken": _token(html),
    }
    if not on:
        return {
            "wlanDisabled": "ON",
            **limit,
            **same,
            "basicrates": "0",
            "operrates": "0",
            **tail,
        }
    bits = int(band) + 1
    basic = 0xF if bits & 1 else 0
    operating = basic
    if bits & 6:
        operating |= 0xFF0
        if not bits & 1:
            basic = 0x1F0
    if bits & 8:
        if not bits & 3:
            operating |= 0xFFF
        basic = 0xF if bits & 1 else 0x1F0 if bits & 2 else 0xF
    operating |= basic
    ticked = {
        name: "ON"
        for name in (
            "wlHide",
            "wl_access",
            "wl_wmm_func",
            "shortGI0",
            "powerincrease",
            "powersaving",
        )
        if _checked(boxes.get(name, ""))
    }
    side = {}
    if value("Band2G5GSupport") == "1" and channel != "0":
        side["ctlband"] = picks.get("ctlband", "")
    return {
        "band": band,
        "mode": picks.get("mode") or "0",
        "ssid": ssid,
        **ticked,
        "chanwid": picks.get("chanwid", ""),
        **side,
        "chan": channel,
        "txpower": picks.get("txpower", ""),
        **limit,
        "regdomain_demo": picks["regdomain_demo"],
        **same,
        "basicrates": str(basic),
        "operrates": str(operating),
        **tail,
    }


def parse_router(fibre: str, lan: str, wifi: str, wan: str) -> RouterData:
    """Join the four status pages into one reading."""
    pon = _headed(fibre)
    links = _items(wan, "links")
    link = next(
        (x for x in links if x.get("strStatus") == "up" and x.get("gateway")),
        links[0] if links else {},
    )
    errors = [_whole(pon.get(f"Rx {kind} Error Frame")) for kind in ("FEC", "HEC")]
    up = link.get("strStatus") == "up"
    return RouterData(
        fibre_connected=pon.get("Connect state", "").lower().startswith("registered"),
        received_power=_number(pon.get("Rx Power")),
        sent_power=_number(pon.get("Tx Power")),
        temperature=_number(pon.get("Temperature")),
        voltage=_number(pon.get("Voltage")),
        laser_current=_number(pon.get("Bias Current")),
        errors=None if errors == [None, None] else sum(e or 0 for e in errors),
        lost_frames=_whole(pon.get("Tx Lose Frame")),
        received_bytes=_whole(pon.get("Rx Bytes")),
        sent_bytes=_whole(pon.get("Tx Bytes")),
        internet=up if links else None,
        ip_address=(link.get("ipAddr") or None) if up else None,
        ports=parse_ports(lan),
        networks=parse_networks(wifi),
        clients=parse_clients(wifi, lan),
    )


class NetlinkClient:
    """Talk to one router, one page at a time."""

    def __init__(self, session: aiohttp.ClientSession, host: str) -> None:
        """Remember where the router is."""
        self._session = session
        self._base = f"http://{host}"
        self._lock = asyncio.Lock()

    async def _request(
        self,
        path: str,
        data: dict[str, str] | None = None,
        referer: str = "admin/login.asp",
    ) -> tuple[int, str]:
        headers = {"Referer": f"{self._base}/{referer}"} if data else None
        try:
            async with self._session.request(
                "POST" if data else "GET",
                f"{self._base}/{path}",
                data=data,
                headers=headers,
                allow_redirects=False,
                timeout=TIMEOUT,
            ) as response:
                raw = await response.read()
                status = response.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise NetlinkError(f"no answer: {type(err).__name__}") from err
        try:
            return status, raw.decode("utf-8")
        except UnicodeDecodeError:
            return status, raw.decode("gbk", "replace")

    async def _page(self, path: str, mark: str) -> str:
        """Return a status page, or raise LoginNeeded when the router shows another."""
        status, html = await self._request(path)
        if status >= 500:
            raise NetlinkError(f"the router answered {status}")
        if status != 200 or _LOGIN_FORM.search(html) or not re.search(mark, html, re.I):
            raise LoginNeeded("the router asks for its login")
        return html

    async def login_form(self) -> LoginForm:
        """Open the login page and return the code it shows."""
        async with self._lock:
            status, html = await self._request("admin/login.asp")
        if status != 200:
            raise NotNetlink(f"the login page answered {status}")
        return parse_login(html)

    async def logged_in(self) -> bool:
        """Tell whether the router still remembers this login."""
        try:
            await self.info()
        except LoginNeeded:
            return False
        return True

    async def login(
        self, username: str, password: str, form: LoginForm, code: str
    ) -> None:
        """Log in with this code."""
        if _clock() - form.opened > FORM_LIFETIME:
            raise CodeTooOld("the code is too old")
        if form.code and not code:
            raise LoginRefused("no code was typed")
        async with self._lock:
            await self._request(
                "boaform/admin/formLogin",
                {
                    "username1": username,
                    "psd1": password,
                    "verification_code": code,
                    "username": username,
                    "psd": password,
                    "sec_lang": "0",
                    "loginSelinit": "",
                    "ismobile": "",
                    "csrftoken": form.token,
                },
            )
        if not await self.logged_in():
            raise LoginRefused("the router did not accept this login")

    async def login_by_itself(self, username: str, password: str) -> None:
        """Log in with the code that the page shows. Only when a person allowed it.

        Two tries with a new code each. More could make the router lock the login.
        """
        for last in (False, True):
            form = await self.login_form()
            try:
                await self.login(username, password, form, form.code)
            except LoginRefused:
                if last:
                    raise
            else:
                return

    async def info(self) -> DeviceInfo:
        """Read the model, serial number and firmware."""
        async with self._lock:
            return parse_info(
                await self._page("status_device_basic_info.asp", "Firmware Version")
            )

    async def read(self) -> RouterData:
        """Read the four status pages, one after the other."""
        async with self._lock:
            return parse_router(
                fibre=await self._page("status_epon.asp", "Rx Power"),
                lan=await self._page("status_ethernet_info.asp", "ethers"),
                wifi=await self._page("status_wlan_info_11n.asp", "RSSI"),
                wan=await self._page("status_net_connet_info.asp", "WAN Status"),
            )

    async def ports(self) -> dict[int, Port]:
        """Read only the LAN ports, to notice a cable quickly."""
        async with self._lock:
            return parse_ports(await self._page("status_ethernet_info.asp", "ethers"))

    async def _soft(self, path: str, mark: str) -> str | None:
        """Read a page that not every model has."""
        try:
            return await self._page(path, mark)
        except LoginNeeded:
            return None

    async def settings(self) -> Settings:
        """Read the settings that can be changed."""
        async with self._lock:
            upnp = await self._soft("app_upnp.asp", "formUpnp")
            attack = await self._soft("secu_firewall_dosprev.asp", "dosEnble")
            level = await self._soft("secu_firewall_level.asp", "filterLevel")
            blocked = await self._soft("secu_macfilter_src.asp", "formRteMacFilter")
            plan = await self._soft("sys_schedule.asp", "formSysSchedule")
            ddns = await self._soft("app_ddns_show.asp", "formDDNS")
            ips = await self._soft("secu_portfilter_cfg.asp", "formPortFilter")
            sites = await self._soft("secu_urlfilter_cfg.asp", "formURL")
        found = Settings(mac_filter=parse_filter(blocked) if blocked else None)
        if upnp:
            found.upnp = any(
                _attribute(t, "name") == "daemon"
                and _attribute(t, "value") == "1"
                and _checked(t)
                for t in _inputs(upnp)
            )
        if attack:
            found.attack_protection = not re.search(r"dosEnble\s*=\s*false", attack)
        if level:
            found.firewall_high = not re.search(r"filterLevel\s*=\s*0", level)
        if plan and (day := re.search(r"var _day\s*=\s*(\d+)", plan)):
            found.daily_restart = day[1] != "0"
        if ddns:
            found.dynamic_dns = bool(re.search(r"ddnsEnable\s*=\s*true", ddns))
        # A white list opens only what is on it, so it is never turned on from here.
        if ips and not re.search(r"whtflag\s*=\s*true", ips):
            found.address_blocking = bool(re.search(r"ipfilterEnable\s*=\s*true", ips))
        if sites and re.search(r"urlFilterMode\s*=\s*false", sites):
            found.website_blocking = bool(
                re.search(r"urlfilterEnble\s*=\s*true", sites)
            )
        return found

    async def _send(self, path: str, page: str, fields: dict[str, str]) -> None:
        status, html = await self._request(path, fields, page)
        if _LOGIN_FORM.search(html):
            raise LoginNeeded("the router asks for its login")
        if status >= 400:
            raise ChangeRefused(f"the router answered {status}")

    async def set_upnp(self, on: bool) -> None:
        """Turn UPnP on or off."""
        page = "app_upnp.asp"
        async with self._lock:
            html = await self._page(page, "formUpnp")
            fields = {"daemon": "1" if on else "0"}
            choice = re.search(
                r"""<select\b[^>]*name=["']?ext_if.*?(<option\b[^>]*>)""",
                html,
                re.S | re.I,
            )
            if on and choice:
                fields["ext_if"] = _attribute(choice[1], "value") or ""
            fields |= {"save": "Save", "submit-url": f"/{page}"}
            fields["csrftoken"] = _token(html)
            await self._send("boaform/admin/formUpnp", page, fields)

    async def set_attack_protection(self, on: bool) -> None:
        """Turn the protection against floods of traffic on or off."""
        page = "secu_firewall_dosprev.asp"
        async with self._lock:
            html = await self._page(page, "dosEnble")
            await self._send(
                "boaform/admin/formDos",
                page,
                {
                    "dosEnble": "on" if on else "off",
                    "apply": "Apply Changes",
                    "submit-url": f"/{page}",
                    "csrftoken": _token(html),
                },
            )

    async def set_firewall_high(self, on: bool) -> None:
        """Set the firewall to High, or to Low."""
        page = "secu_firewall_level.asp"
        async with self._lock:
            html = await self._page(page, "filterLevel")
            await self._send(
                "boaform/admin/formFirewall",
                page,
                {
                    "filterLevel": "2" if on else "0",
                    "apply": "Apply Changes",
                    "submit-url": "",
                    "csrftoken": _token(html),
                },
            )

    async def set_wifi(self, band: str, on: bool) -> None:
        """Turn one Wi-Fi on or off, and wait until the router shows it."""
        page = "wlbasic.asp"
        async with self._lock:
            networks = parse_networks(
                await self._page("status_wlan_info_11n.asp", "RSSI")
            )
            if (network := networks.get(band)) is None:
                raise ChangeRefused("the router does not show this Wi-Fi")
            if network.on == on:
                return
            await self._request(
                "boaform/formWlanRedirect?redirect-url=/wlbasic.asp"
                f"&wlan_idx={network.index}"
            )
            html = await self._page(page, "formWlanSetup")
            fields = wifi_form(html, network.index, on)
            try:
                await self._send("boaform/admin/formWlanSetup", page, fields)
            except LoginNeeded, ChangeRefused:
                raise
            except NetlinkError:
                pass  # It can take long to answer. The next lines tell the truth.
            for seconds in WIFI_WAITS:
                await asyncio.sleep(seconds)
                try:
                    html = await self._page("status_wlan_info_11n.asp", "RSSI")
                except NetlinkError:
                    continue
                now = parse_networks(html).get(band)
                if now and now.on == on:
                    return
        raise ChangeRefused("the router does not show the change yet")

    async def set_blocked(self, mac: str, blocked: bool) -> None:
        """Add a device to the router's own black list, or remove it."""
        page, path = "secu_macfilter_src.asp", "boaform/admin/formRteMacFilter"
        async with self._lock:
            html = await self._page(page, "formRteMacFilter")
            now = parse_filter(html)
            if not now.usable:
                raise ChangeRefused("the black list of the router is off")
            rules = now.of(mac)
            if bool(rules) == blocked:
                return
            if blocked:
                add = "secu_macfilter_src_add.asp"
                form = await self._page(add, "formRteMacFilter")
                fields = {
                    "mac": mac.replace(":", "-"),
                    "action": "ad",
                    "submit-url": f"/{page}",
                    "csrftoken": _token(form),
                }
                await self._send(path, add, fields)
            else:
                packed = "".join(
                    "d"
                    + "".join(
                        _packed(k) + _packed(v) for k, v in [("name", number), *values]
                    )
                    + "e"
                    for number, values in rules
                )
                fields = {
                    "macFilterEnble": "on",
                    "macFilterMode": "off",
                    "action": "rm",
                    "bcdata": f"l{packed}e",
                    "submit-url": f"{self._base}/{page}",
                    "csrftoken": _token(html),
                }
                await self._send(path, page, fields)
            await asyncio.sleep(1)
            html = await self._page(page, "formRteMacFilter")
            if bool(parse_filter(html).of(mac)) != blocked:
                raise ChangeRefused("the router did not take over the change")

    async def restart(self) -> None:
        """Restart the router. Its login ends, so it asks for a new code."""
        page = "mgm_dev_reboot.asp"
        async with self._lock:
            html = await self._page(page, "formReboot")
            try:
                await self._send(
                    "boaform/admin/formReboot",
                    page,
                    {"submit-url": f"/{page}", "csrftoken": _token(html)},
                )
            except LoginNeeded, ChangeRefused:
                raise
            except NetlinkError:
                pass  # No answer: it is already restarting.
