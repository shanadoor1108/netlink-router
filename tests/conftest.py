"""A simulated Netlink router. Page formats follow a real one, all values are made up."""

from collections.abc import AsyncGenerator
from urllib.parse import parse_qs

from aiohttp import web
import pytest

PASSWORD = "made-up-password"


def mac(number: int) -> str:
    """Return a made-up MAC address."""
    return f"02:00:00:00:03:{number:02d}"


def _table(**rows: object) -> str:
    return "".join(
        f"<tr>\n <th width=40%>{k.replace('_', ' ')}</th>\n <td>{v}</td>\n </tr>"
        for k, v in rows.items()
    )


def _item(**values: object) -> str:
    return ", ".join(
        f'new it("{k}", {v if isinstance(v, int) else chr(34) + str(v) + chr(34)})'
        for k, v in values.items()
    )


class FakeRouter:
    """Answers like the router, and counts what it was asked."""

    def __init__(self) -> None:
        """Start logged out."""
        self.inside = False
        self.broken = False
        self.other_page = False
        self.number = 0
        self.logins: list[dict[str, str]] = []
        self.paths: list[tuple[str, str]] = []
        self.received = 15_000_000_000
        self.sent = 1_000_000_000
        self.clients = [(mac(1), -46), (mac(2), -80)]
        self.serial = "MADEUPSERIAL"
        self.host = ""
        self.lan_1 = "up"
        self.upnp = True
        self.attack = False
        self.high = False
        self.wifi_off = [0, 1]
        self.opened = 0
        self.filter_on = False
        self.blocked = ["02-00-00-00-0a-0a"]
        self.deaf = False
        self.no_settings = False
        self.changes: list[tuple[str, dict[str, str]]] = []

    @property
    def code(self) -> str:
        """Every login page has another code."""
        return f"aB{self.number}c"

    def _login_page(self) -> str:
        self.number += 1
        if self.other_page:
            return "<html>Another device</html>"
        return (
            "<script>function CreateCode()\n{\n document.getElementById('check_code')"
            f".value='{self.code}';\n}}\n var  verificationenable = \"1\";</script>"
            "<form action=/boaform/admin/formLogin method=POST>"
            f"<input type='hidden' name='csrftoken' value='tok{self.number}' /></form>"
        )

    def _pages(self) -> dict[str, str]:
        leases = "\n".join(
            f'clts.push(new it_nr("{i}", {_item(devname=name, macAddr=mac(i + 1), ipAddr=f"192.168.1.{30 + i}", liveTime="6000")}));'
            for i, name in enumerate(("Phone", "wlan0", "Printer"))
        )
        ports = "\n".join(
            f'ethers.push(new it_nr("{i}", {_item(ifname=f"Port_{i + 1}", rx_bytes=5, tx_bytes=6)}));'
            for i in range(2)
        )
        wifi = "".join(
            f"ssid_drv[{i}]='{name}';\n\tchannel_drv[{i}]='{channel}';\nwlanDisabled[{i}]={off};\nBand2G5GSupport[{i}]={band};\n"
            for i, (name, channel, off, band) in enumerate(
                (
                    ("Home 5", 52, self.wifi_off[0], 2),
                    ("Home &amp; 24", 6, self.wifi_off[1], 1),
                )
            )
        )
        rows = "".join(
            f'<tr class="tbl_body"><td align=center><font size=2>{m.upper()}</td><td>1</td><td>2</td><td>130</td><td align=center><font size=2>{signal}</td><td>no</td></tr>'
            for m, signal in self.clients
        )
        wan = _item(
            servName="x",
            protocol="PPPoE",
            ipAddr="203.0.113.9",
            vlanId=0,
            strStatus="up",
            gateway="203.0.113.1",
        )
        return {
            "status_device_basic_info.asp": _table(
                Device_model="XPON+2GE+1POTS+2WIFI",
                Device_SN=self.serial,
                Hardware_Version="V4.1",
                Firmware_Version="V2.1.07-211126",
            ),
            "status_epon.asp": _table(
                Connect_state="Registered,Certificated",
                Tx_Power="1.823904  dBm",
                Rx_Power="-21.426675  dBm",
                Temperature="33.750000  &#8451",
                Voltage="3.433000 V",
                Bias_Current="10.450000 mA",
                Tx_Bytes=self.sent,
                Rx_Bytes=self.received,
                Rx_FEC_Error_Frame=2,
                Rx_HEC_Error_Frame=1,
                Tx_Lose_Frame=0,
            ),
            "status_ethernet_info.asp": f"<SCRIPT>var ethers = new Array();\n{ports}\n{leases}\n</SCRIPT><tr><td>Port_1</td><td>{self.lan_1}</td><td>1000 M</td></tr><tr><td><font size=2>Port_2</td><td><font size=2>down</td><td><font size=2></td></tr>",
            "status_wlan_info_11n.asp": f"<script>{wifi}</script>RSSI (dBm){rows}",
            "status_net_connet_info.asp": f'WAN Status <script>links.push(new it_nr("0", {wan}));</script>',
        }

    def _settings(self) -> dict[str, str]:
        if self.no_settings:
            return {}
        token = "<input type='hidden' name='csrftoken' value='tok' />"
        on, off = ("checked", "") if self.upnp else ("", "checked")
        rules = "".join(
            f'push(new it_nr("{i}", new it("mac", "{m}")));'
            for i, m in enumerate(self.blocked)
        )
        second = self.opened
        return {
            "app_upnp.asp": f'<form action=/boaform/admin/formUpnp><input type="radio" value="0" name="daemon" {off}><input type="radio" value="1" name="daemon" {on}><select name="ext_if"><option value="65535">x</select>{token}',
            "secu_firewall_dosprev.asp": f"cgi.dosEnble = {str(self.attack).lower()};{token}",
            "secu_firewall_level.asp": f"cgi.filterLevel = {2 if self.high else 0};{token}",
            "secu_macfilter_src.asp": f"<script>cgi.macFilterEnble = {str(self.filter_on).lower()};cgi.macFilterMode = false;{rules}</script><form action=/boaform/admin/formRteMacFilter>{token}",
            "secu_macfilter_src_add.asp": f"<form action=/boaform/admin/formRteMacFilter>{token}",
            "mgm_dev_reboot.asp": f'<form action="/boaform/admin/formReboot">{token}',
            "wlbasic.asp": f"""<form action=/boaform/admin/formWlanSetup name="wlanSetup"><script>var defaultChan; defaultChan={6 if second else 0}
 function f(){{ document.wlanSetup.chanwid.value = 1; }}</script><select size=1 name=band><option value=3>A<option value=10>BGN<option value=75>AC</select><select size="1" name="mode"><option selected value="0">AP<option value="1">Client</select>
<input type=text name=ssid value="{"Home &amp; 24" if second else "Home 5"}"><input type='checkbox' name='wlHide' value="OFF" ><input type='checkbox' name='wl_wmm_func' value="ON" checked>
<select name="chanwid"><option value="0">20<option value="1">40<option value="2">80</select><select name="ctlband"><option value="0">U<option value="1">L</select><select name="chan"></select><select name="txpower"><option value="0">100%<option value="1">75%</select><select name=wl_limitstanum><option value="0">Off<option value="1">On</select><input name="wl_stanum">
<select name="regdomain_demo"><option value="1">1<option value="3">3<option value="14">14</select><input type="hidden" value="/admin/wlbasic.asp" name="submit-url"><input type="hidden" name="wlan_idx" value={second}><input type="hidden" name="Band2G5GSupport" value={1 if second else 2}><input type="hidden" name="wlanBand2G5GSelect" value=><input type="hidden" name="dfs_enable" value=1>
<script> document.wlanSetup.band.value = {10 if second else 75};
document.wlanSetup.chanwid.value = {0 if second else 2};
document.wlanSetup.ctlband.value = 1;
document.wlanSetup.txpower.selectedIndex = 1;
document.wlanSetup.regdomain_demo.selectedIndex = 2;</script>{token}</form>""",
        }

    def _change(self, name: str, form: dict[str, str]) -> None:
        self.changes.append((name, form))
        if self.deaf or form.get("csrftoken") != "tok":
            return
        if name == "formUpnp":
            self.upnp = form["daemon"] == "1"
        elif name == "formDos":
            self.attack = form["dosEnble"] == "on"
        elif name == "formFirewall":
            self.high = form["filterLevel"] == "2"
        elif name == "formWlanSetup":
            self.wifi_off[int(form["wlan_idx"])] = int("wlanDisabled" in form)
        elif name == "formReboot":
            self.inside = False
        elif name == "formRteMacFilter" and form["action"] == "ad":
            self.blocked.append(form["mac"])
        elif name == "formRteMacFilter":
            self.blocked = [m for m in self.blocked if f"17:{m}e" not in form["bcdata"]]

    async def answer(self, request: web.Request) -> web.Response:
        """Answer one request."""
        path = request.path.lstrip("/")
        self.paths.append((request.method, path))
        if self.broken:
            return web.Response(status=503)
        if path == "admin/login.asp":
            return web.Response(text=self._login_page(), content_type="text/html")
        if path == "boaform/admin/formLogin":
            form = parse_qs(await request.text(), keep_blank_values=True)
            sent = {k: v[0] for k, v in form.items()}
            self.logins.append(sent)
            self.inside = (
                sent["username"] == sent["username1"] == "admin"
                and sent["psd"] == sent["psd1"] == PASSWORD
                and sent["verification_code"] == self.code
                and sent["csrftoken"] == f"tok{self.number}"
            )
            return web.Response(status=302, headers={"Location": "/"})
        if not self.inside:
            return web.Response(
                text='<script>top.location.href="/admin/login.asp"</script>'
            )
        if path == "boaform/formWlanRedirect":
            self.opened = int(request.query["wlan_idx"])
            return web.Response(status=302, headers={"Location": "/wlbasic.asp"})
        if path.startswith("boaform/"):
            form = parse_qs(await request.text(), keep_blank_values=True)
            self._change(path.split("/")[-1], {k: v[0] for k, v in form.items()})
            return web.Response(status=302, headers={"Location": "/"})
        pages = self._pages() | self._settings()
        if path not in pages:
            return web.Response(status=404)
        return web.Response(text=pages[path], content_type="text/html")


@pytest.fixture
async def router(socket_enabled) -> AsyncGenerator[FakeRouter]:
    """Run the simulated router."""
    fake = FakeRouter()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fake.answer)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    fake.host = f"127.0.0.1:{runner.addresses[0][1]}"
    yield fake
    await runner.cleanup()


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations) -> None:
    """Let Home Assistant find the integration."""
