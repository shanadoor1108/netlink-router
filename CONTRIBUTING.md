# Help to improve Netlink Router

You don't need to know programming. The most useful help is to try the integration with your router and tell what happened.

## What needs testing most

- **Other Netlink models and firmware versions.** Only one was tested: `XPON+2GE+1POTS+2WIFI`, hardware V4.1, firmware V2.1.07-211126.
- **The login with the code, and the controls.** They were tested with a simulated router only. Try controls while you are at home.

## How to tell us

- **It works, or it does not:** open an [issue](https://github.com/shanadoor1108/netlink-router/issues/new/choose) and choose **Router report**. The model and firmware are on the status page of the router. **Download diagnostics** in Home Assistant gives a report without names, addresses, serial number or password.
- **An idea or a question:** use [Discussions](https://github.com/shanadoor1108/netlink-router/discussions).

## Change the code

The integration is in `custom_components/netlink_router`, and its tests are in `tests`. Please open an issue first for bigger changes. The integration must never fill in or skip the router's login code.
## Before you post anything

Remove passwords, your public IP address, serial numbers, MAC addresses and Wi-Fi names from texts and pictures. Never post a backup file or a saved router page without checking it first.