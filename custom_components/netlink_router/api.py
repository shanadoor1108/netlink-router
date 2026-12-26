"""Read a Netlink fibre router (HGU) through its own web pages.

The login page of the router shows a code. This client only passes on the code
that a person typed. It never fills it in by itself. The router remembers a login
by address, so the code is needed again only after the router ends the login.

Only status pages are read. Nothing on the router is changed.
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


class CodeTooOld(NetlinkError):
    """The login page was opened too long ago. A new code is needed."""


@dataclass(slots=True)
class LoginForm:
    """The login page that is waiting for its code."""

    code: str
    token: str
    opened: float = field(default_factory=time.monotonic)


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
        self, path: str, data: dict[str, str] | None = None
    ) -> tuple[int, str]:
        headers = {"Referer": f"{self._base}/admin/login.asp"} if data else None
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
        """Log in with the code that a person typed."""
        if time.monotonic() - form.opened > FORM_LIFETIME:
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
