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
                (("Home 5", 52, 0, 2), ("Home &amp; 24", 6, 1, 1))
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
            "status_ethernet_info.asp": f"<SCRIPT>var ethers = new Array();\n{ports}\n{leases}\n</SCRIPT><tr><td>Port_1</td><td>up</td><td>1000 M</td></tr><tr><td><font size=2>Port_2</td><td><font size=2>down</td><td><font size=2></td></tr>",
            "status_wlan_info_11n.asp": f"<script>{wifi}</script>RSSI (dBm){rows}",
            "status_net_connet_info.asp": f'WAN Status <script>links.push(new it_nr("0", {wan}));</script>',
        }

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
        pages = self._pages()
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
