"""
aervyra/interfaces.py
---------------------
Core data structures and abstract plant interface.

All communication between the agent and any physical or simulated plant goes
through PlantInterface.  Simulator, serial ESP32 and future BMS adapters all
implement this interface; swapping them changes no agent code.

Sign convention (locked A1):
  Heater ON = cooling analogue.  Q_cool(u) > 0 removes heat from the modelled
  space.  Higher PWM duty => more "cooling" in the grey-box model.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from abc import ABC, abstractmethod


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class LinkState(enum.Enum):
    """State of the physical or simulated communication link."""
    CONNECTED = "CONNECTED"
    HEARTBEAT_LOST = "HEARTBEAT_LOST"
    LOCAL_THERMOSTAT = "LOCAL_THERMOSTAT"


class DataSource(enum.Enum):
    """Tags every reading so logs are never ambiguous about origin."""
    SIMULATOR = "simulator"
    HARDWARE = "hardware"
    BMS = "bms"


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """
    One sensor snapshot from the plant.

    All fields are present; validity is tracked via *valid_flags* and by the
    validation layer — not by Optional types.  This keeps downstream code
    explicit about what it checks.

    valid_flags keys (all bool):
        temp_ok, humidity_ok, bus_v_ok, current_ok, power_ok, seq_ok, ts_ok
    """
    ts: datetime                    # UTC timestamp of measurement
    seq: int                        # monotonic sequence number from plant
    temp_c: float                   # DS18B20 temperature [°C]
    humidity_pct: float             # DHT22 relative humidity [%]
    bus_v: float                    # INA226 bus voltage [V]
    current_a: float                # INA226 current [A]
    power_w: float                  # INA226 power [W]
    valid_flags: dict[str, bool]    # per-signal validity
    source: DataSource              # simulator or hardware or bms

    def is_fully_valid(self) -> bool:
        """True only when every flag is True."""
        return all(self.valid_flags.values())

    def invalid_signals(self) -> list[str]:
        """Returns names of signals that failed validation."""
        return [k for k, v in self.valid_flags.items() if not v]


# ---------------------------------------------------------------------------
# Command
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Command:
    """
    Setpoint sent to the plant.

    pwm_duty is in [0.0, 1.0].  The safety supervisor clamps this before
    it ever reaches PlantInterface.send().  setpoint_c is advisory for
    future BMS integration.
    """
    ts: datetime                        # UTC timestamp of command
    seq: int                            # monotonic sequence number (agent-side)
    pwm_duty: float                     # normalised duty cycle [0.0, 1.0]
    setpoint_c: Optional[float] = None  # advisory temperature setpoint [°C]

    def __post_init__(self) -> None:
        if not (0.0 <= self.pwm_duty <= 1.0):
            raise ValueError(
                f"pwm_duty must be in [0, 1], got {self.pwm_duty}"
            )


# ---------------------------------------------------------------------------
# Acknowledgement
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Ack:
    """
    Acknowledgement returned by PlantInterface.send().

    accepted=False means the plant (or firmware watchdog) rejected the
    command; the agent must log this and enter the safe state.
    """
    ts: datetime
    seq: int        # echoes Command.seq
    accepted: bool
    reason: str = ""


# ---------------------------------------------------------------------------
# PlantInterface (abstract)
# ---------------------------------------------------------------------------


class PlantInterface(ABC):
    """
    Abstract interface that every plant adapter must implement.

    The agent imports this class only.  It never imports sim.py,
    serial_plant.py or bms_plant.py directly.
    """

    @abstractmethod
    def read(self) -> Reading:
        """
        Block until a new Reading is available, then return it.

        Implementations must never return a Reading with stale or cached data
        without marking the relevant valid_flags as False.
        """
        ...

    @abstractmethod
    def send(self, command: Command) -> Ack:
        """
        Transmit a Command to the plant.

        Must return an Ack.  Must not raise on comms failure — instead return
        Ack(accepted=False, reason=<description>).
        """
        ...

    @abstractmethod
    def heartbeat(self) -> LinkState:
        """
        Query the current link state without sending a command.

        Called by the safety supervisor on every tick to detect link loss.
        """
        ...

    @abstractmethod
    def close(self) -> None:
        """
        Release resources (serial port, socket, …).

        Must be idempotent — safe to call more than once.
        """
        ...
