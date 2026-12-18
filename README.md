# EGOS SDK for Python

A Python SDK for building EGOS hardware modules on Raspberry Pi (or any Python-capable device). Handles MQTT connectivity, device registration, credential management, and the complete EGOS module protocol.

## Quick Start

```python
from egos_sdk import EgosModule, Device

module = EgosModule(
    devices=[
        Device("button1", "button", "Button 1"),
        Device("led1", "led", "Status LED"),
    ],
)

def on_command(device_id, command, parameters):
    print(f"Command for {device_id}: {command}")

module.on_output_command = on_command
module.start()  # blocking
```

## Installation

```bash
pip install -e .

# With GPIO support (Raspberry Pi):
pip install -e ".[gpio]"
```

Or install from the repository:

```bash
pip install git+https://github.com/EGOS-Games/egos-sdk-python.git
```

## Configuration

```python
from egos_sdk import EgosModule, Device
from egos_sdk.module import ModuleConfig, MqttConfig, WifiConfig

config = ModuleConfig(
    module_prefix="my-sensors",     # Auto-generates ID: "my-sensors-{MAC}"
    # module_id="explicit-id-001", # Or set an explicit ID
    wifi=WifiConfig(
        default_ssid="egos",
        default_password="egosegos",
        use_network_manager=True,   # Use nmcli instead of wpa_supplicant
    ),
    mqtt=MqttConfig(
        broker_hostname="egos.local",
        # broker_ip="192.168.1.100",  # Skip discovery
        broker_port=1883,
        keepalive=15,
    ),
)

module = EgosModule(config=config, devices=[...])
```

### Module ID

Auto-generated as `{module_prefix}-{MAC_ADDRESS}` or set explicitly via `module_id`. The ID is used as the MQTT client ID (the controller identifies modules by client ID).

## Defining Devices

```python
devices = [
    Device("button1", "button", "Button 1"),
    Device("sensor1", "sensor", "Temperature", configuration={"unit": "celsius"}),
    Device("motor1", "motor", "Door Motor"),
]
```

- **id** — Unique within the module, used in MQTT topics
- **type** — Device type: `button`, `sensor`, `led`, `motor`, `neopixel`, `keypad`, `lcd`, `switch`, `dmx`, etc.
- **name** — Human-readable name shown in EGOS Studio
- **configuration** — Optional dict for device-specific config

## Publishing Events

```python
# Button press
module.publish_input("button1", "changed", {"pressed": True})

# Sensor reading
module.publish_input("sensor1", "reading", {"temperature": 23.5})

# State update
module.publish_state("led1", {"power": True, "brightness": 100})
```

Both methods return `False` if not connected.

## Handling Commands

```python
def on_command(device_id: str, command: str, parameters: dict | None):
    if device_id == "led1" and command == "setState":
        state = parameters.get("state", "off")
        led.on() if state == "on" else led.off()

    if device_id == "motor1" and command == "forward":
        speed = parameters.get("speed", 50)
        motor.set_speed(speed)

def on_config(device_id: str, config: dict):
    print(f"Config update for {device_id}: {config}")

module.on_output_command = on_command
module.on_configuration = on_config
module.on_connected = lambda: print(f"Connected! ID: {module.module_id}")
module.on_disconnected = lambda: print("Disconnected")
```

## Blocking vs Non-Blocking

```python
# Blocking (for simple scripts):
module.start(blocking=True)

# Non-blocking (for integration with other frameworks):
module.start(blocking=False)
# ... do other work ...
module.stop()  # when done
```

## Connection Behavior

1. **Broker discovery** — Direct IP > hostname resolution > default gateway > fallback
2. **Auto-reconnect** — Exponential backoff from 1s to 30s
3. **Device registration** — Automatic on every MQTT connect
4. **Credential provisioning** — Controller can update WiFi via MQTT (supports NetworkManager and wpa_supplicant)
5. **Last will** — Broker notifies controller on ungraceful disconnect

## WiFi Credential Provisioning

The EGOS controller can remotely update WiFi credentials:

- **Set**: Controller publishes `{"ssid":"MyWiFi","password":"MyPass"}` to `{moduleId}/credentials/set`
- **Reset**: Controller publishes to `{moduleId}/credentials/reset`

The SDK saves credentials via NetworkManager (`nmcli`) or wpa_supplicant config file, depending on your `WifiConfig.use_network_manager` setting.

## MQTT Topics

| Direction | Topic | QoS | Payload |
|-----------|-------|-----|---------|
| Publish | `module/register` | 1 | Device array JSON |
| Publish | `{moduleId}/device/{deviceId}/input` | 0 | `{"command":"...","parameters":{...}}` |
| Publish | `{moduleId}/device/{deviceId}/state` | 0 | State JSON |
| Subscribe | `{moduleId}/device/+/output` | 1 | `{"command":"...","parameters":{...}}` |
| Subscribe | `{moduleId}/device/+/configuration/set` | 1 | Config JSON |
| Subscribe | `{moduleId}/credentials/set` | 1 | `{"ssid":"...","password":"..."}` |
| Subscribe | `{moduleId}/credentials/reset` | 1 | (empty) |
| Last Will | `client/disconnect` | 1 | `{"id":"...","status":"disconnected"}` |

## Example

See `examples/basic_buttons.py` for a complete example with GPIO support. Run it:

```bash
# On Raspberry Pi with hardware:
python examples/basic_buttons.py

# On any machine (simulation mode):
python examples/basic_buttons.py
```

## EGOS Module Protocol Guide (Build Without the SDK)

You don't need this SDK to build an EGOS module. Any device that speaks MQTT can be a module — Arduino, Raspberry Pi, Python script, Node.js app, or anything else. Here's the complete protocol.

### 1. Connect to the MQTT Broker

The EGOS controller runs an MQTT broker (Aedes). Connect to it on port **1883**. On the default EGOS network, the broker is the gateway (the Raspberry Pi running the controller). On other networks, the broker is discoverable via mDNS at `egos.local`.

**Your MQTT client ID must be your module ID.** The controller identifies modules by client ID.

### 2. Generate a Module ID

Your module ID must be unique. The convention is `{type}-{identifier}`, e.g.:
- `my-buttons-001`
- `sensor-module-AABBCCDDEEFF` (using MAC address)
- `custom-puzzle-room3`

### 3. Set a Last Will

Configure your MQTT client's Last Will and Testament so the controller detects disconnections:

- **Topic:** `client/disconnect`
- **Payload:** `{"id":"your-module-id","status":"disconnected"}`
- **QoS:** 1
- **Retain:** false

### 4. Register Your Devices

On connect, publish a JSON array of your devices:

- **Topic:** `module/register`
- **QoS:** 1
- **Payload:**

```json
[
  {
    "id": "button1",
    "type": "button",
    "name": "Button 1"
  },
  {
    "id": "led1",
    "type": "led",
    "name": "Status LED",
    "configuration": {
      "color": "red"
    }
  }
]
```

Each device needs:
- `id` — unique within your module (used in topic paths)
- `type` — device type: `button`, `sensor`, `led`, `motor`, `neopixel`, `keypad`, `lcd`, `switch`, `dmx`, `speaker`, `camera`, etc.
- `name` — human-readable name shown in EGOS Studio
- `configuration` — (optional) device-specific config object

### 5. Subscribe to Command Topics

Subscribe to receive commands from the controller:

```
{moduleId}/device/+/output                 — Output commands (QoS 1)
{moduleId}/device/+/configuration/set      — Configuration updates (QoS 1)
{moduleId}/credentials/set                 — WiFi credential provisioning (QoS 1)
{moduleId}/credentials/reset               — Reset credentials (QoS 1)
```

The `+` is an MQTT single-level wildcard matching any device ID.

### 6. Handle Output Commands

When the controller sends a command, you receive a message on `{moduleId}/device/{deviceId}/output`:

```json
{
  "command": "setState",
  "parameters": {
    "state": "on"
  }
}
```

Parse the `command` string and `parameters` object, then act on them. Common commands by device type:

| Device Type | Commands |
|-------------|----------|
| `led` | `setState` (state: "on"/"off") |
| `motor` | `forward`, `reverse`, `stop` (speed, duration) |
| `neopixel` | `setColor` (pixel, red, green, blue) |
| `lcd` | `write` (line, char, text), `clear` |
| `dmx` | `setChannel`, `setChannels`, `blackout`, `restore` |

### 7. Publish Input Events

When a device's state changes (button pressed, sensor reading, etc.), publish to:

- **Topic:** `{moduleId}/device/{deviceId}/input`
- **QoS:** 0
- **Payload:**

```json
{
  "command": "changed",
  "parameters": {
    "pressed": true
  }
}
```

Common input event patterns:

```json
// Button press/release
{"command": "changed", "parameters": {"pressed": true}}

// Sensor reading
{"command": "reading", "parameters": {"temperature": 23.5, "humidity": 65}}

// Keypad key press
{"command": "keyPress", "parameters": {"key": "5"}}

// QR/RFID scan
{"command": "scanned", "parameters": {"value": "ABC123"}}
```

### 8. Publish State Updates (Optional)

Publish current device state to:

- **Topic:** `{moduleId}/device/{deviceId}/state`
- **QoS:** 0
- **Payload:** Your device state as JSON

### 9. Handle Credential Provisioning (Optional)

If you want the controller to manage your WiFi credentials:

**On `{moduleId}/credentials/set`:**
```json
{"ssid": "MyWiFi", "password": "MyPassword"}
```
Save these credentials and reconnect to the new network.

**On `{moduleId}/credentials/reset`:**
Clear saved credentials and revert to defaults.

### Complete Topic Reference

| Direction | Topic | QoS | Payload |
|-----------|-------|-----|---------|
| Publish | `module/register` | 1 | Device array JSON |
| Publish | `{moduleId}/device/{deviceId}/input` | 0 | `{"command":"...","parameters":{...}}` |
| Publish | `{moduleId}/device/{deviceId}/state` | 0 | State JSON |
| Subscribe | `{moduleId}/device/+/output` | 1 | `{"command":"...","parameters":{...}}` |
| Subscribe | `{moduleId}/device/+/configuration/set` | 1 | Config JSON |
| Subscribe | `{moduleId}/credentials/set` | 1 | `{"ssid":"...","password":"..."}` |
| Subscribe | `{moduleId}/credentials/reset` | 1 | (empty) |
| Last Will | `client/disconnect` | 1 | `{"id":"...","status":"disconnected"}` |

### Minimal Python Example

```python
import json
import paho.mqtt.client as mqtt

MODULE_ID = "my-python-module-001"
DEVICES = [
    {"id": "sensor1", "type": "sensor", "name": "Temperature Sensor"}
]

def on_connect(client, userdata, flags, rc):
    # Register devices
    client.publish("module/register", json.dumps(DEVICES), qos=1)
    # Subscribe to commands
    client.subscribe(f"{MODULE_ID}/device/+/output", qos=1)

def on_message(client, userdata, msg):
    data = json.loads(msg.payload)
    print(f"Command: {data['command']}, Params: {data.get('parameters', {})}")

client = mqtt.Client(client_id=MODULE_ID)
client.will_set("client/disconnect",
                json.dumps({"id": MODULE_ID, "status": "disconnected"}), qos=1)
client.on_connect = on_connect
client.on_message = on_message
client.connect("egos.local", 1883)

# Publish a sensor reading
client.publish(f"{MODULE_ID}/device/sensor1/input",
               json.dumps({"command": "reading", "parameters": {"temperature": 22.5}}))

client.loop_forever()
```

## Requirements

- Python 3.9+
- paho-mqtt >= 2.0
- gpiozero (optional, for Raspberry Pi GPIO)
