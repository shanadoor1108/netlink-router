# Changelog

## 0.3.0

- **Automatic login:** Home Assistant fills in the saved password and the code when the router ends the login. Off until you turn it on. It stops after 2 refused tries
- **New actions** for DNS servers, Dynamic DNS, fixed addresses, port forwards, the Wi-Fi name and password, and blocking an address or a website
- **Get settings** returns these lists, without passwords
- **New switches:** Restart every day, Dynamic DNS, Block by address, and Block websites

The page formats follow a real router. Changing settings and the automatic login were tested with a simulated router only. Please [tell us](https://github.com/shanadoor1108/netlink-router/issues) how they work on yours.

## 0.2.0

- **Restart** button for the router
- **Wi-Fi 2.4 GHz** and **Wi-Fi 5 GHz** on and off
- Switches for the **firewall level**, **attack protection** and **UPnP**
- **Block a device** with the router's own black list
- **Allow changes** is off at first, so nothing can be changed until you turn it on
- **LAN 1** and **LAN 2** now notice an unplugged cable within about 5 seconds

The new controls were tested with a simulated router only. Please [tell us](https://github.com/shanadoor1108/netlink-router/issues) how they work on yours.

## 0.1.0

First version. It only looks, and changes nothing on the router.

- Login with the code that you type, and a message in Home Assistant when the router asks for a new one
- Fibre signal, temperature and errors
- Internet, download and upload speed, and data used
- LAN ports with their cable speed
- Wi-Fi names, and which Wi-Fi devices are home or away
