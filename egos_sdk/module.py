"""
Core EGOS module implementation.

Provides the EgosModule class that handles MQTT connectivity, device
registration, credential management, and the full EGOS protocol.
"""

import json
import logging
import socket
import time
import threading
import uuid
from dataclasses import dataclass, field
from typing import Callable, Optional

import paho.mqtt.client as mqtt

logger = logging.getLogger("egos_sdk")


@dataclass
class Device:
    """Definition of a single device within an EGOS module."""

    id: str
    """Unique device ID within the module (e.g., 'button1')"""

    type: str
    """Device type (e.g., 'button', 'sensor', 'led', 'motor')"""

    name: str
    """Human-readable name shown in EGOS Studio"""

    configuration: Optional[dict] = None
    """Optional device-specific configuration"""

    def to_dict(self) -> dict:
        d = {"id": self.id, "type": self.type, "name": self.name}
        if self.configuration:
            d["configuration"] = self.configuration
        return d


@dataclass
class WifiConfig:
    """WiFi credential management configuration."""

    default_ssid: str = "egos"
    default_password: str = "egosegos"
    config_file: str = "/etc/wpa_supplicant/wpa_supplicant.conf"
    use_network_manager: bool = False


@dataclass
class MqttConfig:
    """MQTT broker configuration."""

    broker_hostname: str = "egos.local"
    broker_ip: Optional[str] = None
    broker_port: int = 1883
    keepalive: int = 15
    connect_timeout: float = 10.0
    reconnect_delay: float = 1.0
    max_reconnect_delay: float = 30.0
    fallback_threshold: int = 5


@dataclass
class ModuleConfig:
    """Top-level EGOS module configuration."""

    module_id: Optional[str] = None
    """Explicit module ID. If None, auto-generated from prefix + MAC."""

    module_prefix: str = "module"
    """Prefix for auto-generated module ID."""

    wifi: WifiConfig = field(default_factory=WifiConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)


# Callback type aliases
OutputCommandCallback = Callable[[str, str, Optional[dict]], None]
ConfigurationCallback = Callable[[str, dict], None]
ConnectedCallback = Callable[[], None]
DisconnectedCallback = Callable[[], None]


class EgosModule:
    """
    EGOS module client.

    Handles MQTT connectivity, device registration, credential provisioning,
    and the complete EGOS module protocol.

    Usage::

        module = EgosModule(
            config=ModuleConfig(module_prefix="my-sensors"),
            devices=[
                Device("sensor1", "sensor", "Temperature"),
                Device("led1", "led", "Status LED"),
            ],
        )
        module.on_output_command = handle_command
        module.start()  # blocking
        # or
        module.start(blocking=False)  # non-blocking
    """

    def __init__(
        self,
        config: Optional[ModuleConfig] = None,
        devices: Optional[list[Device]] = None,
    ):
        self.config = config or ModuleConfig()
        self.devices = devices or []

        # Generate module ID
        if self.config.module_id:
            self._module_id = self.config.module_id
        else:
            mac = self._get_mac_address()
            self._module_id = f"{self.config.module_prefix}-{mac}"

        # Callbacks
        self.on_output_command: Optional[OutputCommandCallback] = None
        self.on_configuration: Optional[ConfigurationCallback] = None
        self.on_connected: Optional[ConnectedCallback] = None
        self.on_disconnected: Optional[DisconnectedCallback] = None

        # State
        self._client: Optional[mqtt.Client] = None
        self._connected = False
        self._consecutive_timeouts = 0
        self._stop_event = threading.Event()

        logger.info("EGOS Module initialized: %s (%d devices)",
                     self._module_id, len(self.devices))

    @property
    def module_id(self) -> str:
        """The module's unique identifier."""
        return self._module_id

    @property
    def is_connected(self) -> bool:
        """Whether the module is connected to the MQTT broker."""
        return self._connected

    # --------------------------------------------------------------------------
    # Lifecycle
    # --------------------------------------------------------------------------

    def start(self, blocking: bool = True) -> None:
        """
        Start the module. Connects to the MQTT broker and begins operation.

        Args:
            blocking: If True (default), blocks forever. If False, runs in
                      a background thread.
        """
        self._stop_event.clear()
        self._setup_mqtt()

        if blocking:
            self._connection_loop()
        else:
            thread = threading.Thread(target=self._connection_loop, daemon=True)
            thread.start()

    def stop(self) -> None:
        """Stop the module and disconnect from the broker."""
        logger.info("Stopping module %s", self._module_id)
        self._stop_event.set()
        if self._client:
            self._client.disconnect()
            self._client.loop_stop()
            self._client = None
        self._connected = False

    # --------------------------------------------------------------------------
    # Publishing
    # --------------------------------------------------------------------------

    def publish_input(self, device_id: str, command: str,
                      parameters: Optional[dict] = None) -> bool:
        """
        Publish an input event from a device.

        Args:
            device_id: Device ID (e.g., "button1")
            command: Command name (e.g., "changed", "reading")
            parameters: Optional parameter dict (e.g., {"pressed": True})

        Returns:
            True if published successfully.
        """
        if not self._connected or not self._client:
            return False

        topic = f"{self._module_id}/device/{device_id}/input"
        payload = {"command": command, "parameters": parameters or {}}

        result = self._client.publish(topic, json.dumps(payload), qos=0)
        return result.rc == mqtt.MQTT_ERR_SUCCESS

    def publish_state(self, device_id: str, state: dict) -> bool:
        """
        Publish a state update for a device.

        Args:
            device_id: Device ID
            state: State dict to publish

        Returns:
            True if published successfully.
        """
        if not self._connected or not self._client:
            return False

        topic = f"{self._module_id}/device/{device_id}/state"
        result = self._client.publish(topic, json.dumps(state), qos=0)
        return result.rc == mqtt.MQTT_ERR_SUCCESS

    # --------------------------------------------------------------------------
    # MQTT Setup
    # --------------------------------------------------------------------------

    def _setup_mqtt(self) -> None:
        """Configure the MQTT client."""
        self._client = mqtt.Client(
            client_id=self._module_id,
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        )

        # Last will
        lwt = json.dumps({"id": self._module_id, "status": "disconnected"})
        self._client.will_set("client/disconnect", lwt, qos=1, retain=False)

        # Callbacks
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    def _connection_loop(self) -> None:
        """Main connection loop with retry and broker discovery."""
        delay = self.config.mqtt.reconnect_delay

        while not self._stop_event.is_set():
            broker_host, broker_port = self._resolve_broker()
            logger.info("Connecting to MQTT broker %s:%d", broker_host, broker_port)

            try:
                self._client.connect(broker_host, broker_port,
                                      keepalive=self.config.mqtt.keepalive)
                self._client.loop_start()
                delay = self.config.mqtt.reconnect_delay  # reset on successful connect

                # Wait until stop requested or disconnected
                while not self._stop_event.is_set() and self._client.is_connected():
                    self._stop_event.wait(timeout=1.0)

            except (ConnectionRefusedError, OSError, socket.error) as e:
                logger.warning("MQTT connection failed: %s", e)
                self._consecutive_timeouts += 1

            if self._stop_event.is_set():
                break

            # Exponential backoff
            logger.info("Reconnecting in %.1fs...", delay)
            self._stop_event.wait(timeout=delay)
            delay = min(delay * 2, self.config.mqtt.max_reconnect_delay)

    # --------------------------------------------------------------------------
    # MQTT Callbacks
    # --------------------------------------------------------------------------

    def _on_connect(self, client, userdata, flags, rc, properties=None) -> None:
        if rc != 0:
            logger.error("MQTT connect failed: rc=%d", rc)
            return

        logger.info("Connected to MQTT broker")
        self._connected = True
        self._consecutive_timeouts = 0

        # Register devices
        self._register_devices()

        # Subscribe to command topics
        client.subscribe(f"{self._module_id}/device/+/output", qos=1)
        client.subscribe(f"{self._module_id}/device/+/configuration/set", qos=1)
        client.subscribe(f"{self._module_id}/credentials/set", qos=1)
        client.subscribe(f"{self._module_id}/credentials/reset", qos=1)
        logger.info("Subscribed to command topics")

        if self.on_connected:
            self.on_connected()

    def _on_disconnect(self, client, userdata, flags, rc, properties=None) -> None:
        logger.warning("Disconnected from MQTT broker (rc=%d)", rc)
        self._connected = False
        if self.on_disconnected:
            self.on_disconnected()

    def _on_message(self, client, userdata, msg) -> None:
        topic = msg.topic

        if topic.endswith("/credentials/set"):
            self._handle_credentials_set(msg.payload)
        elif topic.endswith("/credentials/reset"):
            self._handle_credentials_reset()
        elif topic.endswith("/configuration/set"):
            self._handle_configuration(topic, msg.payload)
        elif topic.endswith("/output"):
            self._handle_output_command(topic, msg.payload)

    # --------------------------------------------------------------------------
    # Device Registration
    # --------------------------------------------------------------------------

    def _register_devices(self) -> None:
        payload = json.dumps([d.to_dict() for d in self.devices])
        self._client.publish("module/register", payload, qos=1)
        logger.info("Registered %d devices", len(self.devices))

    # --------------------------------------------------------------------------
    # Message Handlers
    # --------------------------------------------------------------------------

    def _handle_output_command(self, topic: str, payload: bytes) -> None:
        if not self.on_output_command:
            return

        device_id = self._extract_device_id(topic)
        if not device_id:
            return

        try:
            data = json.loads(payload)
            command = data.get("command", "")
            parameters = data.get("parameters")
            self.on_output_command(device_id, command, parameters)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in output command")

    def _handle_configuration(self, topic: str, payload: bytes) -> None:
        if not self.on_configuration:
            return

        device_id = self._extract_device_id(topic)
        if not device_id:
            return

        try:
            data = json.loads(payload)
            self.on_configuration(device_id, data)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in configuration message")

    def _handle_credentials_set(self, payload: bytes) -> None:
        try:
            data = json.loads(payload)
            ssid = data.get("ssid", "")
            password = data.get("password", "")

            if not ssid or not password:
                logger.warning("Invalid credentials: missing ssid or password")
                return

            logger.info("Received new WiFi credentials (SSID: %s)", ssid)
            self._save_wifi_credentials(ssid, password)

        except json.JSONDecodeError:
            logger.warning("Invalid JSON in credentials message")

    def _handle_credentials_reset(self) -> None:
        logger.info("Resetting WiFi credentials to defaults")
        self._save_wifi_credentials(
            self.config.wifi.default_ssid,
            self.config.wifi.default_password,
        )

    # --------------------------------------------------------------------------
    # WiFi Credential Management
    # --------------------------------------------------------------------------

    def _save_wifi_credentials(self, ssid: str, password: str) -> None:
        """Save WiFi credentials using NetworkManager or wpa_supplicant."""
        import subprocess

        if self.config.wifi.use_network_manager:
            try:
                # Delete existing connection if present
                subprocess.run(
                    ["nmcli", "connection", "delete", ssid],
                    capture_output=True, timeout=10,
                )
                # Add new connection
                subprocess.run(
                    ["nmcli", "device", "wifi", "connect", ssid,
                     "password", password],
                    check=True, capture_output=True, timeout=30,
                )
                logger.info("WiFi credentials saved via NetworkManager")
            except subprocess.CalledProcessError as e:
                logger.error("Failed to save WiFi via NetworkManager: %s", e)
            except FileNotFoundError:
                logger.error("nmcli not found — is NetworkManager installed?")
        else:
            try:
                config_content = (
                    f'network={{\n'
                    f'    ssid="{ssid}"\n'
                    f'    psk="{password}"\n'
                    f'    key_mgmt=WPA-PSK\n'
                    f'}}\n'
                )
                config_file = self.config.wifi.config_file
                # Read existing config, replace or append network block
                try:
                    with open(config_file, "r") as f:
                        existing = f.read()
                except FileNotFoundError:
                    existing = ""

                # Simple approach: write the network block
                # In production, you'd parse and update properly
                with open(config_file, "w") as f:
                    # Keep header lines (country, ctrl_interface, etc.)
                    lines = existing.split("\n")
                    header_lines = []
                    for line in lines:
                        if line.strip().startswith("network="):
                            break
                        header_lines.append(line)
                    f.write("\n".join(header_lines))
                    if header_lines and header_lines[-1].strip():
                        f.write("\n")
                    f.write(config_content)

                logger.info("WiFi credentials saved to %s", config_file)

                # Reconfigure wpa_supplicant
                subprocess.run(
                    ["wpa_cli", "-i", "wlan0", "reconfigure"],
                    capture_output=True, timeout=10,
                )
            except PermissionError:
                logger.error("Permission denied writing WiFi config — run as root?")
            except Exception as e:
                logger.error("Failed to save WiFi credentials: %s", e)

    # --------------------------------------------------------------------------
    # Broker Discovery
    # --------------------------------------------------------------------------

    def _resolve_broker(self) -> tuple[str, int]:
        """Resolve the MQTT broker address."""
        cfg = self.config.mqtt

        # Direct IP
        if cfg.broker_ip:
            return cfg.broker_ip, cfg.broker_port

        # Try mDNS / hostname resolution
        hostname = cfg.broker_hostname
        try:
            ip = socket.gethostbyname(hostname)
            logger.info("Resolved %s -> %s", hostname, ip)
            return ip, cfg.broker_port
        except socket.gaierror:
            logger.warning("Could not resolve %s, trying gateway...", hostname)

        # Try default gateway (EGOS network: controller is the gateway)
        gateway = self._get_default_gateway()
        if gateway:
            logger.info("Using default gateway as broker: %s", gateway)
            return gateway, cfg.broker_port

        # Fallback to hostname
        return hostname, cfg.broker_port

    # --------------------------------------------------------------------------
    # Helpers
    # --------------------------------------------------------------------------

    @staticmethod
    def _extract_device_id(topic: str) -> Optional[str]:
        """Extract device_id from topic like '{moduleId}/device/{deviceId}/output'."""
        parts = topic.split("/")
        try:
            device_idx = parts.index("device")
            if device_idx + 1 < len(parts):
                return parts[device_idx + 1]
        except ValueError:
            pass
        return None

    @staticmethod
    def _get_mac_address() -> str:
        """Get a MAC-based identifier for this machine."""
        mac = uuid.getnode()
        return f"{mac:012X}"

    @staticmethod
    def _get_default_gateway() -> Optional[str]:
        """Get the default gateway IP address."""
        try:
            with open("/proc/net/route", "r") as f:
                for line in f:
                    fields = line.strip().split()
                    if len(fields) >= 3 and fields[1] == "00000000":
                        # Gateway is in hex, little-endian
                        gw_hex = fields[2]
                        gw_bytes = bytes.fromhex(gw_hex)
                        return f"{gw_bytes[3]}.{gw_bytes[2]}.{gw_bytes[1]}.{gw_bytes[0]}"
        except (FileNotFoundError, PermissionError):
            pass
        return None
