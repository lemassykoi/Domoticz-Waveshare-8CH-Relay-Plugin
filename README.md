# Domoticz Waveshare 8-Channel Ethernet Relay Plugin

<p align="center">
  <img src="images/modbus-poe-eth-relay.png" width="300" alt="Waveshare Modbus POE ETH Relay">
</p>

A Domoticz Python plugin for the [Waveshare Modbus POE ETH Relay](https://www.waveshare.com/wiki/Modbus_POE_ETH_Relay). It exposes each of the eight relay channels as an independent Domoticz On/Off switch.

## Features

- Eight independent relay switches
- Reads the real state of all relays rather than assuming commands succeeded
- Supports both factory-default Modbus RTU over TCP and native Modbus TCP
- Non-blocking network I/O through `Domoticz.Connection`
- Automatic reconnect, request timeout handling, and Domoticz timed-out indication
- Automatic room-plan creation and assignment for newly created switches
- No third-party Python packages

## Device preparation

For the easiest initial setup, keep the relay module in its factory protocol mode:

1. Connect the module and the Domoticz host to the same LAN.
2. Give the module either a static address or a DHCP lease with a router-side reservation. The plugin needs its address to remain stable.
3. Configuration is available through the module's web interface. If its factory address is outside your LAN subnet, temporarily add an address from that subnet to a Linux host or bridge interface. VirCom is optional.
4. Keep **Working Mode** set to `TCP Server`.
5. Keep serial settings at `115200, 8, N, 1`; Waveshare says these must not be changed.
6. Keep **Transfer Protocol** set to `None` for Modbus RTU over TCP.
7. If advanced gateway settings are available, select **Multi-host non-storage Modbus gateway**. Waveshare warns that the storage gateway mode can issue extra queries and make the relay controller stop responding.
8. Restart the module after applying the configuration.

Waveshare's Raspberry Pi demo uses TCP port `4196` for RTU over TCP. If VirCom shows a different local port, use that value in the plugin.

Alternatively, set **Transfer Protocol** to `Modbus TCP protocol`, choose the non-storage gateway, and configure the plugin for Modbus TCP on port `502`.

## Installation

```bash
cd /path/to/domoticz/plugins
git clone https://github.com/lemassykoi/Domoticz-Waveshare-8CH-Relay-Plugin.git
```

Restart Domoticz so it discovers the plugin. Then open **Setup → Hardware**, add **Waveshare Modbus POE ETH Relay (8CH)**, and enter the module's network settings.

## Configuration

| Parameter | Description | Default |
|---|---|---|
| IP Address | Stable static or DHCP-reserved address of the relay module | — |
| TCP Port | Module's local TCP server port | `4196` |
| Protocol | `Modbus RTU over TCP` or `Modbus TCP` | RTU over TCP |
| Poll Interval | Relay-state refresh interval, 2–300 seconds | `10` |
| Slave ID | Modbus unit address; Waveshare defaults to 1 | `1` |
| Room Plan Name | Room plan for newly created switches | `Waveshare Relay` |
| Debug | None, plugin debug, or full framework debug | None |

The plugin creates **Relay 1** through **Relay 8**. Rename them in Domoticz after creation to match the connected circuits.

## Protocol behavior

The plugin uses the Waveshare V2 register map:

| Operation | Function | Address |
|---|---:|---:|
| Read all eight states | `0x01` (Read Coils) | `0x0000`, quantity 8 |
| Turn one relay on/off | `0x05` (Write Single Coil) | `0x0000`–`0x0007` |

Only one Modbus request is in flight at a time. On/Off commands take priority over periodic polling. A relay switch changes in Domoticz only after a matching write acknowledgement or a state read. Failed connectivity marks all eight switches timed out and reconnects automatically.

## Electrical safety

The relay terminals are **dry contacts**: the board does not provide voltage or current to the controlled load. External power must be wired through each relay's COM and NO/NC contacts.

Mains and pool-pump wiring should be installed by a qualified electrician with suitable isolation and leakage/overcurrent protection. A pump is an inductive load with startup current above its running current; verify the relay/contact rating with adequate margin and use the protection recommended by the pump and relay manufacturers. Waveshare recommends a fuse or circuit breaker plus an RC snubber or varistor for inductive loads. Always disconnect power before wiring or maintenance.

## First hardware test

Before connecting mains loads:

1. Start with no loads attached to the relay contacts.
2. Confirm the plugin connects and all eight switches appear.
3. Toggle each switch and verify the corresponding relay LED/click.
4. Confirm Domoticz returns to the actual hardware state after a refresh.
5. Power-cycle the module and verify automatic reconnection and the reported states.
6. Only then have the final load wiring installed and test each circuit separately.

## License

MIT License — see [LICENSE](LICENSE).
