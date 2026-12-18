#!/usr/bin/env python3
"""
EGOS SDK Example — Basic Buttons

Demonstrates a simple EGOS module with 4 buttons and 1 LED on a Raspberry Pi.
Buttons publish press/release events. The LED is controlled via output commands.

Hardware:
    - 4 buttons on GPIO 4, 5, 6, 7 (active low with internal pull-up)
    - 1 LED on GPIO 8 (active high)

Requirements:
    pip install egos-sdk[gpio]
"""

import logging
import time

from egos_sdk import EgosModule, Device
from egos_sdk.module import ModuleConfig

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

# --------------------------------------------------------------------------
# Device Definitions
# --------------------------------------------------------------------------

devices = [
    Device("button1", "button", "Button 1"),
    Device("button2", "button", "Button 2"),
    Device("button3", "button", "Button 3"),
    Device("button4", "button", "Button 4"),
    Device("led1", "led", "Status LED"),
]

# --------------------------------------------------------------------------
# GPIO Setup (optional — requires gpiozero)
# --------------------------------------------------------------------------

try:
    from gpiozero import Button, LED as GpioLED

    BUTTON_PINS = [4, 5, 6, 7]
    LED_PIN = 8

    buttons = [Button(pin, pull_up=True, bounce_time=0.05) for pin in BUTTON_PINS]
    led = GpioLED(LED_PIN)
    HAS_GPIO = True
except ImportError:
    print("gpiozero not installed — running in simulation mode")
    HAS_GPIO = False

# --------------------------------------------------------------------------
# Module Setup
# --------------------------------------------------------------------------

module = EgosModule(
    config=ModuleConfig(module_prefix="basic-buttons"),
    devices=devices,
)


def on_command(device_id: str, command: str, parameters: dict | None) -> None:
    """Handle output commands from the EGOS controller."""
    print(f"Command: device={device_id}, command={command}, params={parameters}")

    if device_id == "led1" and command == "setState" and parameters:
        state = parameters.get("state", "off")
        if HAS_GPIO:
            if state == "on":
                led.on()
            else:
                led.off()
        print(f"LED {'ON' if state == 'on' else 'OFF'}")


def on_connected() -> None:
    print(f"Connected to EGOS! Module ID: {module.module_id}")


module.on_output_command = on_command
module.on_connected = on_connected

# --------------------------------------------------------------------------
# Button Event Handlers
# --------------------------------------------------------------------------

if HAS_GPIO:
    for i, button in enumerate(buttons):
        device_id = f"button{i + 1}"

        def make_handler(did):
            def on_press():
                module.publish_input(did, "changed", {"pressed": True})
                print(f"{did} PRESSED")

            def on_release():
                module.publish_input(did, "changed", {"pressed": False})
                print(f"{did} RELEASED")

            return on_press, on_release

        press, release = make_handler(device_id)
        button.when_pressed = press
        button.when_released = release

# --------------------------------------------------------------------------
# Run
# --------------------------------------------------------------------------

if __name__ == "__main__":
    print("Starting EGOS Basic Buttons Example...")

    if not HAS_GPIO:
        # Simulation mode: start non-blocking and simulate button presses
        module.start(blocking=False)
        time.sleep(3)

        for i in range(1, 5):
            module.publish_input(f"button{i}", "changed", {"pressed": True})
            time.sleep(0.5)
            module.publish_input(f"button{i}", "changed", {"pressed": False})
            time.sleep(0.5)

        print("Simulation complete. Press Ctrl+C to exit.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            module.stop()
    else:
        # Real GPIO mode: block forever
        try:
            module.start(blocking=True)
        except KeyboardInterrupt:
            module.stop()
