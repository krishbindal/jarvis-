"""Shared PortAudio input selection for the dashboard and offline checks."""
from dataclasses import dataclass


@dataclass(frozen=True)
class InputSelection:
    index: int
    name: str
    host: str


def input_devices(sd):
    """Enumerate capture-capable entries without opening a stream."""
    try:
        hosts = sd.query_hostapis()
        return {
            index: (device["name"], hosts[device["hostapi"]]["name"])
            for index, device in enumerate(sd.query_devices())
            if device["max_input_channels"] > 0
        }
    except Exception:
        return {}


def input_settings(sd, selected=None, *, devices=None):
    """Bind an explicit choice to its displayed identity, never another input."""
    settings = {"samplerate": 16000, "dtype": "int16", "channels": 1}
    if selected is None:
        return settings
    current = input_devices(sd) if devices is None else devices
    if (type(selected.index) is not int or selected.index < 0 or
            current.get(selected.index) != (selected.name, selected.host)):
        raise ValueError("Input changed. Select the device again.")
    settings["device"] = selected.index
    if selected.host == "Windows WASAPI":
        settings["extra_settings"] = sd.WasapiSettings(auto_convert=True)
    return settings
