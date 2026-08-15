# Waveshare Modbus POE ETH Relay Plugin
# Author: lemassykoi
#
"""
<plugin key="Waveshare8CHRelay" name="Waveshare Modbus POE ETH Relay (8CH)" author="lemassykoi" version="0.1.0"
        wikilink="https://github.com/lemassykoi/Domoticz-Waveshare-8CH-Relay-Plugin"
        externallink="https://www.waveshare.com/wiki/Modbus_POE_ETH_Relay">
    <description>
        <h2>Waveshare Modbus POE ETH Relay (8 channels)</h2><br/>
        Controls and monitors all eight relay channels over Ethernet.<br/>
        Supports the factory-default Modbus RTU-over-TCP mode and native Modbus TCP.<br/>
        Relay outputs are dry contacts and do not supply power.
    </description>
    <params>
        <param field="Address" label="IP Address" width="200px" required="true"/>
        <param field="Port" label="TCP Port" width="75px" required="true" default="4196"/>
        <param field="Mode1" label="Protocol" width="200px" required="true">
            <options>
                <option label="Modbus RTU over TCP (factory default)" value="rtu" default="true"/>
                <option label="Modbus TCP" value="tcp"/>
            </options>
        </param>
        <param field="Mode2" label="Poll Interval (seconds)" width="75px" required="true" default="10"/>
        <param field="Mode3" label="Slave ID" width="75px" required="true" default="1"/>
        <param field="Mode4" label="Room Plan Name" width="200px" required="false" default="Waveshare Relay"/>
        <param field="Mode6" label="Debug" width="150px">
            <options>
                <option label="None" value="0" default="true"/>
                <option label="Plugin Debug" value="2"/>
                <option label="All" value="1"/>
            </options>
        </param>
    </params>
</plugin>
"""
import Domoticz  # type: ignore
import json
import struct
import time
import urllib.parse


NUM_RELAYS = 8
CONNECTION_NAME = "WaveshareRelay"
PLAN_CONNECTION_NAME = "DomoticzPlanHTTP"
REQUEST_TIMEOUT = 4
RECONNECT_DELAY = 5

EXCEPTION_NAMES = {
    1: "illegal function",
    2: "illegal data address",
    3: "illegal data value",
    4: "server failure",
    5: "acknowledge",
    6: "device busy",
}

_domoticz_port = None


def get_domoticz_http_port():
    with open("/proc/self/cmdline", "rb") as f:
        args = [a.decode() for a in f.read().split(b'\x00') if a]
    for i, arg in enumerate(args):
        if arg == "-www" and i + 1 < len(args):
            return int(args[i + 1])
    return None


def modbus_crc(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


class ModbusException(ValueError):
    def __init__(self, code):
        self.code = code
        name = EXCEPTION_NAMES.get(code, "unknown exception")
        super().__init__(f"device returned {name} (code 0x{code:02x})")


class RoomPlanManager:
    def __init__(self):
        self.conn = None
        self.plan_name = ""
        self.state = "IDLE"
        self.plan_idx = None
        self.plan_device_set = set()
        self.pending_add = []
        self.current_add = None
        self.next_reconnect = 0

    def start(self, plan_name, port, created_device_idxs):
        self.plan_name = plan_name
        self.pending_add = [str(x) for x in created_device_idxs if x is not None]
        if not self.pending_add or not self.plan_name or not port:
            return
        self.conn = Domoticz.Connection(
            Name=PLAN_CONNECTION_NAME, Transport="TCP/IP", Protocol="HTTP",
            Address="127.0.0.1", Port=str(port)
        )
        self.state = "GET_PLANS"
        self.conn.Connect()

    def stop(self):
        if self.conn and (self.conn.Connected() or self.conn.Connecting()):
            self.conn.Disconnect()
        self.conn = None
        self.state = "IDLE"

    def on_connect(self, status, description):
        if status != 0:
            Domoticz.Error(f"PlanHTTP connect failed: {description}")
            self.next_reconnect = time.monotonic() + RECONNECT_DELAY
            return
        self._send_next()

    def on_disconnect(self):
        if self.state in ("IDLE", "DONE", "ERROR"):
            return
        if self.current_add and self.current_add not in self.pending_add:
            self.pending_add.insert(0, self.current_add)
        self.current_add = None
        self.plan_idx = None
        self.plan_device_set.clear()
        self.state = "GET_PLANS"
        self.next_reconnect = time.monotonic() + RECONNECT_DELAY

    def on_heartbeat(self):
        if (self.conn and self.state not in ("IDLE", "DONE", "ERROR")
                and time.monotonic() >= self.next_reconnect
                and not self.conn.Connected() and not self.conn.Connecting()):
            self.next_reconnect = time.monotonic() + RECONNECT_DELAY
            self.conn.Connect()

    def on_message(self, data):
        if not isinstance(data, dict) or "Status" not in data:
            return
        if data["Status"] != "200":
            Domoticz.Error(f"PlanHTTP API returned HTTP {data['Status']}")
            self.state = "ERROR"
            return
        raw = data.get("Data", b"")
        try:
            obj = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
        except Exception as e:
            Domoticz.Error(f"PlanHTTP invalid JSON: {e}")
            self.state = "ERROR"
            return
        self._handle_response(obj)
        self._send_next()

    def _send_api(self, params):
        query = urllib.parse.urlencode(params)
        self.conn.Send({
            "Verb": "GET",
            "URL": f"/json.htm?{query}",
            "Headers": {
                "Host": "127.0.0.1",
                "Accept": "application/json",
                "Connection": "keep-alive",
            },
        })

    def _send_next(self):
        if self.state in ("IDLE", "DONE", "ERROR"):
            return
        if self.state in ("GET_PLANS", "GET_PLANS_AFTER_CREATE"):
            self._send_api({"type": "command", "param": "getplans", "order": "name", "used": "true"})
        elif self.state == "ADD_PLAN":
            self._send_api({"type": "command", "param": "addplan", "name": self.plan_name})
        elif self.state == "GET_PLAN_DEVICES":
            self._send_api({"type": "command", "param": "getplandevices", "idx": int(self.plan_idx)})
        elif self.state == "ADD_DEVICE_NEXT":
            self._add_next_device()

    def _add_next_device(self):
        while self.pending_add:
            device_idx = self.pending_add.pop(0)
            if device_idx in self.plan_device_set:
                continue
            self.current_add = device_idx
            self._send_api({
                "type": "command",
                "param": "addplanactivedevice",
                "activeidx": int(device_idx),
                "activetype": 0,
                "idx": int(self.plan_idx),
            })
            return
        self.state = "DONE"
        Domoticz.Log(f"Room plan '{self.plan_name}' sync complete.")

    def _handle_response(self, obj):
        if obj.get("status") != "OK" and self.state != "GET_PLAN_DEVICES":
            Domoticz.Error(f"PlanHTTP API error in state {self.state}: {obj}")
            self.state = "ERROR"
            return
        if self.state in ("GET_PLANS", "GET_PLANS_AFTER_CREATE"):
            found = None
            for plan in obj.get("result", []) or []:
                if plan.get("Name") == self.plan_name:
                    found = plan.get("idx")
                    break
            if found:
                self.plan_idx = found
                self.state = "GET_PLAN_DEVICES"
            elif self.state == "GET_PLANS":
                self.state = "ADD_PLAN"
            else:
                Domoticz.Error(f"Created plan '{self.plan_name}' but failed to find its IDX.")
                self.state = "ERROR"
        elif self.state == "ADD_PLAN":
            self.state = "GET_PLANS_AFTER_CREATE"
        elif self.state == "GET_PLAN_DEVICES":
            self.plan_device_set = {
                str(device.get("devidx")) for device in obj.get("result", []) or []
                if device.get("devidx") is not None
            }
            self.state = "ADD_DEVICE_NEXT"
        elif self.state == "ADD_DEVICE_NEXT":
            self.current_add = None


class BasePlugin:
    def __init__(self):
        self.connection = None
        self.plan_manager = RoomPlanManager()
        self.protocol = "rtu"
        self.poll_interval = 10
        self.slave_id = 1
        self.connected = False
        self.receive_buffer = bytearray()
        self.pending = None
        self.command_queue = []
        self.transaction_id = 0
        self.next_poll = 0
        self.next_reconnect = 0
        self.stopping = False

    def onStart(self):
        global _domoticz_port

        if Parameters["Mode6"] != "0":
            Domoticz.Debugging(int(Parameters["Mode6"]))
            DumpConfigToLog()

        try:
            port = int(Parameters["Port"])
            self.poll_interval = int(Parameters["Mode2"])
            self.slave_id = int(Parameters["Mode3"])
        except ValueError:
            Domoticz.Error("TCP port, poll interval, and slave ID must be integers.")
            return
        self.protocol = Parameters["Mode1"]
        if not 1 <= port <= 65535:
            Domoticz.Error("TCP port must be between 1 and 65535.")
            return
        if not 2 <= self.poll_interval <= 300:
            Domoticz.Error("Poll interval must be between 2 and 300 seconds.")
            return
        if not 1 <= self.slave_id <= 247:
            Domoticz.Error("Slave ID must be between 1 and 247.")
            return
        if self.protocol not in ("rtu", "tcp"):
            Domoticz.Error(f"Unknown Modbus protocol: {self.protocol}")
            return

        created_device_idxs = []
        for unit in range(1, NUM_RELAYS + 1):
            if unit not in Devices:
                Domoticz.Device(Name=f"Relay {unit}", Unit=unit, TypeName="Switch", Used=1).Create()
                created_device_idxs.append(Devices[unit].ID)

        _domoticz_port = get_domoticz_http_port()
        room_plan_name = Parameters.get("Mode4", "Waveshare Relay").strip() or "Waveshare Relay"
        if _domoticz_port and created_device_idxs:
            self.plan_manager.start(room_plan_name, _domoticz_port, created_device_idxs)

        self.connection = Domoticz.Connection(
            Name=CONNECTION_NAME,
            Transport="TCP/IP",
            Protocol="None",
            Address=Parameters["Address"],
            Port=str(port),
        )
        self.stopping = False
        self.next_poll = 0
        self.next_reconnect = 0
        Domoticz.Heartbeat(1)
        Domoticz.Log(
            f"Waveshare relay started: {Parameters['Address']}:{port}, "
            f"{'RTU over TCP' if self.protocol == 'rtu' else 'Modbus TCP'}, slave {self.slave_id}."
        )
        self.connection.Connect()

    def onStop(self):
        self.stopping = True
        self.plan_manager.stop()
        if self.connection and (self.connection.Connected() or self.connection.Connecting()):
            self.connection.Disconnect()
        self.connection = None
        self.connected = False
        self.pending = None
        self.receive_buffer.clear()
        Domoticz.Log("Waveshare relay plugin stopped.")

    def onConnect(self, Connection, Status, Description):
        if Connection.Name == PLAN_CONNECTION_NAME:
            self.plan_manager.on_connect(Status, Description)
            return
        if Connection.Name != CONNECTION_NAME or self.stopping:
            return
        if Status != 0:
            self.connected = False
            self.next_reconnect = time.monotonic() + RECONNECT_DELAY
            self._set_timed_out(True)
            Domoticz.Error(f"Waveshare relay connection failed: {Description} (status {Status}).")
            return
        self.connected = True
        self.receive_buffer.clear()
        self.next_poll = 0
        Domoticz.Log(f"Connected to Waveshare relay at {Connection.Address}:{Connection.Port}.")
        self._dispatch_next()

    def onMessage(self, Connection, Data):
        if Connection.Name == PLAN_CONNECTION_NAME:
            self.plan_manager.on_message(Data)
            return
        if Connection.Name != CONNECTION_NAME:
            return
        raw = Data.get("Data", b"") if isinstance(Data, dict) else Data
        if isinstance(raw, str):
            raw = raw.encode("latin-1")
        if not isinstance(raw, (bytes, bytearray)):
            Domoticz.Error(f"Unsupported relay response type: {type(raw).__name__}")
            return
        self.receive_buffer.extend(raw)
        Domoticz.Debug(f"RX: {bytes(raw).hex(' ')}")
        try:
            frame = self._extract_frame()
            if frame is None:
                return
            if self.receive_buffer:
                Domoticz.Debug(f"Discarding unexpected trailing data: {bytes(self.receive_buffer).hex(' ')}")
                self.receive_buffer.clear()
            self._handle_response(frame)
        except ModbusException as e:
            Domoticz.Error(f"Modbus request rejected: {e}")
            if e.code in (5, 6):
                self._request_failed()
            else:
                rejected = self.pending
                self.pending = None
                self.receive_buffer.clear()
                if rejected and rejected["kind"] == "read":
                    self.next_poll = time.monotonic() + self.poll_interval
                else:
                    self.next_poll = 0
                self._dispatch_next()
        except ValueError as e:
            Domoticz.Error(f"Invalid Modbus response: {e}")
            self._request_failed()

    def onCommand(self, Unit, Command, Level, Hue):
        if Unit < 1 or Unit > NUM_RELAYS:
            Domoticz.Error(f"Unknown relay unit: {Unit}")
            return
        if Command not in ("On", "Off"):
            Domoticz.Error(f"Unsupported command for relay {Unit}: {Command}")
            return
        state = Command == "On"
        self.command_queue = [item for item in self.command_queue if item[0] != Unit]
        self.command_queue.append((Unit, state))
        Domoticz.Log(f"Relay {Unit} command queued: {Command}.")
        self._dispatch_next()

    def onHeartbeat(self):
        self.plan_manager.on_heartbeat()
        if self.stopping or not self.connection:
            return
        now = time.monotonic()
        if self.pending and now - self.pending["sent_at"] >= REQUEST_TIMEOUT:
            Domoticz.Error(f"Modbus {self.pending['kind']} request timed out.")
            self._request_failed()
            return
        if not self.connected:
            if now >= self.next_reconnect and not self.connection.Connecting():
                self.next_reconnect = now + RECONNECT_DELAY
                self.connection.Connect()
            return
        self._dispatch_next()

    def onDisconnect(self, Connection):
        if Connection.Name == PLAN_CONNECTION_NAME:
            self.plan_manager.on_disconnect()
            return
        if Connection.Name != CONNECTION_NAME:
            return
        was_connected = self.connected
        self.connected = False
        self.receive_buffer.clear()
        self.next_reconnect = time.monotonic() + RECONNECT_DELAY
        if self.pending:
            self._requeue_pending_write()
            self.pending = None
        if not self.stopping:
            self._set_timed_out(True)
            if was_connected:
                Domoticz.Error("Disconnected from Waveshare relay; reconnecting automatically.")

    def _dispatch_next(self):
        if not self.connected or not self.connection or self.pending:
            return
        if self.command_queue:
            unit, state = self.command_queue.pop(0)
            self._send_write(unit, state)
        elif time.monotonic() >= self.next_poll:
            self._send_read()

    def _send_read(self):
        pdu = bytes((0x01, 0x00, 0x00, 0x00, NUM_RELAYS))
        self._send_request("read", pdu)

    def _send_write(self, unit, state):
        address = unit - 1
        value = 0xFF00 if state else 0x0000
        pdu = struct.pack(">BHH", 0x05, address, value)
        self._send_request("write", pdu, unit=unit, state=state, address=address, value=value)

    def _send_request(self, kind, pdu, **details):
        transaction_id = None
        if self.protocol == "rtu":
            body = bytes((self.slave_id,)) + pdu
            frame = body + modbus_crc(body).to_bytes(2, "little")
        else:
            self.transaction_id = (self.transaction_id % 65535) + 1
            transaction_id = self.transaction_id
            frame = struct.pack(">HHHB", transaction_id, 0, len(pdu) + 1, self.slave_id) + pdu
        self.pending = {
            "kind": kind,
            "function": pdu[0],
            "transaction_id": transaction_id,
            "sent_at": time.monotonic(),
            **details,
        }
        Domoticz.Debug(f"TX ({kind}): {frame.hex(' ')}")
        self.connection.Send(frame)

    def _extract_frame(self):
        if not self.pending:
            self.receive_buffer.clear()
            raise ValueError("response received with no request pending")
        if self.protocol == "tcp":
            if len(self.receive_buffer) < 6:
                return None
            length = int.from_bytes(self.receive_buffer[4:6], "big")
            if length < 2 or length > 254:
                raise ValueError(f"invalid MBAP length {length}")
            frame_length = 6 + length
        else:
            if len(self.receive_buffer) < 2:
                return None
            function = self.receive_buffer[1]
            if function & 0x80:
                frame_length = 5
            elif function == 0x01:
                if len(self.receive_buffer) < 3:
                    return None
                if self.receive_buffer[2] != 1:
                    raise ValueError(
                        f"read-coils response byte count is {self.receive_buffer[2]}, expected 1"
                    )
                frame_length = 6
            elif function == 0x05:
                frame_length = 8
            else:
                raise ValueError(f"unexpected function 0x{function:02x}")
        if len(self.receive_buffer) < frame_length:
            return None
        frame = bytes(self.receive_buffer[:frame_length])
        del self.receive_buffer[:frame_length]
        return frame

    def _handle_response(self, frame):
        request = self.pending
        if self.protocol == "rtu":
            received_crc = int.from_bytes(frame[-2:], "little")
            calculated_crc = modbus_crc(frame[:-2])
            if received_crc != calculated_crc:
                raise ValueError(
                    f"CRC mismatch (received 0x{received_crc:04x}, expected 0x{calculated_crc:04x})"
                )
            slave_id = frame[0]
            function = frame[1]
            payload = frame[2:-2]
        else:
            transaction_id, protocol_id, length, slave_id = struct.unpack(">HHHB", frame[:7])
            if protocol_id != 0 or length != len(frame) - 6:
                raise ValueError("invalid MBAP header")
            if transaction_id != request["transaction_id"]:
                raise ValueError(
                    f"transaction ID {transaction_id} does not match {request['transaction_id']}"
                )
            function = frame[7]
            payload = frame[8:]
        if slave_id != self.slave_id:
            raise ValueError(f"slave ID {slave_id} does not match {self.slave_id}")
        if function == request["function"] | 0x80:
            if len(payload) != 1:
                raise ValueError("malformed Modbus exception")
            raise ModbusException(payload[0])
        if function != request["function"]:
            raise ValueError(f"function 0x{function:02x} does not match request")

        if request["kind"] == "read":
            if len(payload) != 2 or payload[0] != 1:
                raise ValueError("read-coils response must contain exactly one data byte")
            state_bits = payload[1]
            for unit in range(1, NUM_RELAYS + 1):
                self._update_relay(unit, bool(state_bits & (1 << (unit - 1))))
            self.next_poll = time.monotonic() + self.poll_interval
        else:
            if len(payload) != 4:
                raise ValueError("malformed write-coil payload")
            address, value = struct.unpack(">HH", payload)
            if address != request["address"] or value != request["value"]:
                raise ValueError("write acknowledgement does not match request")
            self._update_relay(request["unit"], request["state"])
            self.next_poll = 0

        self.pending = None
        self._dispatch_next()

    def _update_relay(self, unit, state):
        if unit not in Devices:
            return
        n_value = 1 if state else 0
        s_value = "On" if state else "Off"
        if (Devices[unit].nValue != n_value or Devices[unit].sValue != s_value
                or Devices[unit].TimedOut != 0):
            Devices[unit].Update(nValue=n_value, sValue=s_value, TimedOut=0)

    def _set_timed_out(self, timed_out):
        value = 1 if timed_out else 0
        for unit in range(1, NUM_RELAYS + 1):
            if unit in Devices and Devices[unit].TimedOut != value:
                Devices[unit].Update(
                    nValue=Devices[unit].nValue,
                    sValue=Devices[unit].sValue,
                    TimedOut=value,
                )

    def _requeue_pending_write(self):
        if not self.pending or self.pending["kind"] != "write":
            return
        unit = self.pending["unit"]
        if not any(item[0] == unit for item in self.command_queue):
            self.command_queue.insert(0, (unit, self.pending["state"]))

    def _request_failed(self):
        self._requeue_pending_write()
        self.pending = None
        self.receive_buffer.clear()
        self.connected = False
        self.next_reconnect = time.monotonic() + RECONNECT_DELAY
        self._set_timed_out(True)
        if self.connection and (self.connection.Connected() or self.connection.Connecting()):
            self.connection.Disconnect()


global _plugin
_plugin = BasePlugin()


def onStart():
    global _plugin
    _plugin.onStart()


def onStop():
    global _plugin
    _plugin.onStop()


def onConnect(Connection, Status, Description):
    global _plugin
    _plugin.onConnect(Connection, Status, Description)


def onMessage(Connection, Data):
    global _plugin
    _plugin.onMessage(Connection, Data)


def onCommand(Unit, Command, Level, Hue):
    global _plugin
    _plugin.onCommand(Unit, Command, Level, Hue)


def onHeartbeat():
    global _plugin
    _plugin.onHeartbeat()


def onDisconnect(Connection):
    global _plugin
    _plugin.onDisconnect(Connection)


def DumpConfigToLog():
    for x in Parameters:
        if Parameters[x] != "":
            if x == "Password":
                Domoticz.Debug(f"'{x}':'***HIDDEN***'")
            else:
                Domoticz.Debug(f"'{x}':'{Parameters[x]}'")
    Domoticz.Debug(f"Device count: {len(Devices)}")
    for x in Devices:
        Domoticz.Debug(f"Device: {x} - {Devices[x]}")
        Domoticz.Debug(f"Device ID:       '{Devices[x].ID}'")
        Domoticz.Debug(f"Device Name:     '{Devices[x].Name}'")
        Domoticz.Debug(f"Device nValue:    {Devices[x].nValue}")
        Domoticz.Debug(f"Device sValue:   '{Devices[x].sValue}'")
        Domoticz.Debug(f"Device LastLevel: {Devices[x].LastLevel}")
