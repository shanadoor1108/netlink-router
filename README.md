# Netlink Router for Home Assistant

See your **Netlink fibre router** in Home Assistant: the fibre signal, internet speed, LAN ports, Wi-Fi names, and which Wi-Fi devices are at home. If you allow it, you can also restart the router, change its Wi-Fi, DNS, fixed addresses, port forwards and protection, and block devices and websites.

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=shanadoor1108&repository=netlink-router&category=integration)

![The router in Home Assistant with its fibre signal, speed and LAN ports](images/device.png)

*The pictures show a simulated router with made-up names and numbers.*

> **Early version.** Reading was tested with one real router: model `XPON+2GE+1POTS+2WIFI`, hardware V4.1, firmware V2.1.07-211126. The login with the code, the automatic login, and all controls and actions were tested with a simulated router only. Other Netlink models may not work yet. [Tell us](https://github.com/shanadoor1108/netlink-router/issues) how yours does.

## What it can do

| | |
|---|---|
| **Watch** | Fibre signal, internet, speed, LAN ports, Wi-Fi, and who is home |
| **Stay logged in** | [Automatic login](#automatic-login) with the saved password and the code |
| **Wi-Fi** | On and off, name and password |
| **Addresses and DNS** | Fixed addresses, DNS servers and Dynamic DNS |
| **Ports** | Add and remove port forwards, and turn UPnP on or off |
| **Block** | A device, an address, one port or a website |
| **Protect** | Firewall level and attack protection |
| **Restart** | Now, or by itself every day |

Watching works at once. Automatic login, [controls](#controls) and [actions](#actions) are off until you turn them on. It can't make a guest Wi-Fi, because the tested router does not keep guests apart from your own devices.

## What you need

- A Netlink fibre router whose login page asks for a **username, password and code**. The tested one is probably sold as HG323DAC.
- Home Assistant **2026.10 or newer**, on the same home network as the router.
- The Marketplace (Home Assistant 2026.11 or newer) or HACS.

## Install

1. Click the blue button at the top of this page and follow the steps. With HACS, open HACS, choose **Custom repositories** in the menu at the top right, paste `https://github.com/shanadoor1108/netlink-router` and choose the type **Integration**.
2. Download **Netlink Router**, then restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and search for **Netlink Router**.
4. Enter the address of the router, usually `192.168.1.1`, and the username and password of its own web page.
5. The router's code appears. Type it exactly, with capital and small letters. If you ticked **Log in again by itself**, this step is skipped.

![The code of the router and the box to type it](images/code.png)

## When it asks for a new code

The router gives a new code for each login. You need it again only after the router ends the login, for example after a restart. Until you type it, the sensors are unavailable.

1. Go to **Settings > Devices & services**. Netlink Router asks for your attention there.
2. Open it and type the new code. The username is filled in, and the password is kept.

### Automatic login

It is off at first. Turn it on when you add the router, in the message that asks for the code, or later:

1. Go to **Settings > Devices & services > Netlink Router**.
2. Choose **Configure** and turn on **Log in again by itself when the router ends the login**.

Home Assistant then fills in the saved password and the code. It waits a minute if the router ends the login twice in a row, and it stops after 2 refused tries, so that the router is not locked. Use it only for your own router.

![The message for a new code](images/new-code.png)

## What you see

| | Shows |
|---|---|
| **Fibre signal received** | Closer to 0 is stronger. -8 to -25 dBm is good. Below -27 dBm the internet can become slow or stop |
| **Fibre signal sent, temperature, errors** | Health of the fibre part. Voltage, laser current and lost frames are there too, but off at first |
| **Fibre, Internet** | Connected or not |
| **Download speed, Upload speed** | Average since the reading before, about 30 seconds |
| **Downloaded, Uploaded** | Counted by the router. It starts again at 0 after a restart |
| **LAN 1, LAN 2** | Whether a cable is connected, and its speed. An unplugged cable shows within about 5 seconds |
| **Wi-Fi 2.4 GHz, Wi-Fi 5 GHz** | The name of each Wi-Fi, with its channel and whether it is on |
| **Wi-Fi devices** | How many are connected now |
| **One entry per Wi-Fi device** | Home or away, with its signal. A device is away 3 minutes after it leaves the Wi-Fi |
| **Public IP address** | Off at first. Turn it on in the list of entities |

- Many devices don't tell the router their name, so you see an address like `02:00:00:00:03:01`. Click it to give it your own name.
- Devices on a **cable** have no home or away entry, because the router doesn't tell whether they are still there.

## Controls

They are off at first. To turn them on:

1. Go to **Settings > Devices & services > Netlink Router**.
2. Choose **Configure** and turn on **Allow changes to the router**.

| | What it does |
|---|---|
| **Restart** | Restarts the router. After that it asks for a new code, or logs in again by itself |
| **Restart every day** | The router's own daily restart. Its login ends each time. Turn it off if you are asked for the code every day |
| **Wi-Fi 2.4 GHz, Wi-Fi 5 GHz** | Turns this Wi-Fi on or off. If Home Assistant itself uses the router's Wi-Fi, it refuses to turn it off |
| **Firewall on high** | On: High. Off: Low. High can stop some games or video calls |
| **Attack protection** | Blocks floods of traffic |
| **UPnP** | Lets games and apps open ports by themselves. Safer when off |
| **Dynamic DNS** | Turns the router's Dynamic DNS on or off |
| **Block by address**, **Block websites** | Turns the two lists on or off. You fill them with the [actions](#actions) below |
| **Block** and the device name | Blocks this Wi-Fi device. Turn on the ones you want in the list of entities |

You only see the switches that your router has. If you turn **Allow changes** off again, they disappear.

**To block a device**, the router's own black list must be on. Turn it on once:

1. While you are at home, open `http://192.168.1.1/secu_macfilter_src.asp` with your router's address and log in.
2. At **MAC Filtering**, choose **Enable**, and check that the mode is **BlackList**.
3. Never apply an empty **Whitelist**. The router then locks everybody out until a factory reset.

## Actions

Use them under **Settings > Developer tools > Actions**, or in automations and scripts. They need **Allow changes to the router**.

| Action | What it does |
|---|---|
| **Set DNS servers** | One or two servers for all your devices. Empty: your provider's |
| **Add** or **Remove fixed address** | A device always gets the same address. The router keeps 10 at most |
| **Add** or **Remove port forward** | Opens a port from the internet to one device. Anyone on the internet can then reach it |
| **Add** or **Remove Dynamic DNS name** | A name that follows your changing internet address. You need an account at the service |
| **Block** or **Unblock address** | Stops a device from using the internet, completely or on one port. It stays on your home network. Give it a fixed address too |
| **Block** or **Unblock website** | For everyone at home. Secure websites (https) may still open, so try it |
| **Set Wi-Fi name or password** | All devices on that Wi-Fi must join again |
| **Get settings** | Returns all these lists, without passwords |

Example: no internet for a games console at night.

```yaml
action: netlink_router.block_address
data:
  ip: 192.168.1.50
```

After each change the integration reads the page again and tells you if the router did not take it over. It never uses a white list, because that blocks everything that is not on it. It also refuses to cut off Home Assistant itself.

## Together with My Network

The [My Network](https://github.com/shanadoor1108/my-network) app shows the switches and buttons of this integration by itself. It does not read the sensors or lists from it. For the fibre signal, speed, sockets and its own settings window, add the router in My Network too, as type **Netlink**. Use **Automatic login** in both.

## Example: alert when a cable is unplugged

Paste this in a new automation with **Edit in YAML**, and change the notify action to your phone:

```yaml
alias: LAN cable unplugged
triggers:
  - trigger: state
    entity_id:
      - binary_sensor.netlink_router_lan_1
      - binary_sensor.netlink_router_lan_2
    from: "on"
    to: "off"
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: Cable unplugged
      message: "{{ trigger.to_state.name }} has no connection."
```

You also get this alert when the device on that cable is turned off.

## Example: alert when the fibre signal gets weak

Paste this in a new automation with **Edit in YAML**, and change the notify action to your phone:

```yaml
alias: Weak fibre signal
triggers:
  - trigger: numeric_state
    entity_id: sensor.netlink_router_fibre_signal_received
    below: -26
    for: "00:30:00"
conditions:
  - "{{ trigger.from_state.state not in ['unavailable', 'unknown'] }}"
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: Weak fibre signal
      message: "The fibre signal is {{ states('sensor.netlink_router_fibre_signal_received') }} dBm."
```

## Help to improve it

Try it on your equipment and tell us how it works. You don't need to know programming. See [how to help](CONTRIBUTING.md).

## Privacy and safety

- Everything stays between Home Assistant and your router. Nothing is sent to the internet.
- The password is kept in Home Assistant and is part of its backups. The router has no encrypted page, so the password also crosses your home network unencrypted, as it does in your browser. Only home network addresses are accepted.
- The router remembers a login by address, not by program. While you are logged in, other programs on the same Home Assistant can also open the router's pages.
- **Download diagnostics** gives a report without names, addresses, serial number or password.

## Problems and answers

| Problem | Try this |
|---|---|
| The login is refused | Check that the username and password work on the router's own page. Then type the new code, with capital and small letters |
| Not a Netlink login page | Check the address. Your model may have another login page |
| The router does not answer | Home Assistant must be on the same network as the router |
| A control says the router ended the login | Type the new code first, see [When it asks for a new code](#when-it-asks-for-a-new-code), or use [Automatic login](#automatic-login) |
| A **Block** switch is unavailable | The black list of the router is off, see [Controls](#controls) |
| It asks for the code often | The router ended the login, for example because it restarts every day. Turn on [Automatic login](#automatic-login), and look at the switch **Restart every day** |
| You also use [My Network](https://github.com/shanadoor1108/my-network) | Using both for the same router was not tested. If one keeps losing its login, use only one |

This is an independent project. It is not made or supported by Netlink, any internet provider or Home Assistant.
