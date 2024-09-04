"""The sled BMC power bridge.

OpenBMC does not know it is talking to a virtual machine. It drives a power
button line and a reset line, and it reads power-good and POST-complete, the
same as it would on a real DC-SCM sled. This module watches those four pins
over QMP and turns them into blade lifecycle actions, then reports the blade's
state back on the input pins so the BMC's own state machine settles correctly.

Button semantics follow ATX, because that is what the BMC firmware expects:

* a short assertion of the power line toggles the host - on if it is off, a
  graceful ACPI shutdown if it is on;
* holding it for ``long_press_seconds`` cuts power immediately, and the later
  release is then ignored, exactly like the four-second override on real
  hardware;
* a short assertion of the reset line restarts the host.

Both lines are active low by default, again to match hardware. On hardware they
idle high because the platform pulls them up; under emulation nothing does, and
an AST2600 out of reset presents them low, which reads as a button held down
forever. The bridge supplies those pull-ups, which QEMU's GPIO model represents
faithfully: a level written from outside is the external drive, so it is what
the pin reads while firmware leaves the line as an input, and firmware driving
the line as an output overrides it. Releasing the line returns it to idle,
exactly as a resistor would.

The bridge also arms each line only once it has seen it idle. That is belt and
braces for the case where firmware is genuinely holding a line down when the
bridge starts: an assertion already in progress cannot be timed, so it cannot
be classified, and guessing would mean cutting power to a blade nobody asked
about.

Everything the loop needs from the outside - the clock, the pins, the blade -
is injected, so the state machine can be exercised on a host with neither QEMU
nor a BMC.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .blade import Blade
from .gpio import GpioBackend, validate_pin

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PinMap:
    """Which aspeed pins carry which signal.

    Defaults are the Cnuas sled assignment; they must agree with the
    ``gpio-line-names`` in the sled BMC's device tree, which is the contract
    between the firmware and this bridge.
    """

    power_out: str = "gpioI0"  # BMC drives: power button to the host
    reset_out: str = "gpioI1"  # BMC drives: reset to the host
    power_ok: str = "gpioI2"  # BMC reads: host power is good
    post_complete: str = "gpioI3"  # BMC reads: host finished POST

    def validate(self) -> None:
        for pin in (self.power_out, self.reset_out, self.power_ok, self.post_complete):
            validate_pin(pin)
        names = [self.power_out, self.reset_out, self.power_ok, self.post_complete]
        if len(set(names)) != len(names):
            raise ValueError(f"pin map assigns the same pin twice: {names}")


@dataclass
class BridgeConfig:
    """Timing and polarity."""

    pins: PinMap = field(default_factory=PinMap)
    poll_interval: float = 0.2
    long_press_seconds: float = 4.0
    #: How long after power-on the host is considered to have finished POST.
    post_complete_delay: float = 5.0
    power_out_active_low: bool = True
    reset_out_active_low: bool = True
    power_ok_active_low: bool = False
    post_complete_active_low: bool = True
    #: Supply the pull-ups the emulated platform does not have.
    pull_up_buttons: bool = True


@dataclass(frozen=True)
class PinState:
    """One bridged pin, as the CLI reports it."""

    pin: str
    level: int


@dataclass(frozen=True)
class BridgeStatus:
    """A snapshot of the bridge."""

    blade_running: bool
    pins: dict[str, PinState]
    actions: int


def _asserted(level: bool, active_low: bool) -> bool:
    return (not level) if active_low else level


def _level(asserted: bool, active_low: bool) -> bool:
    return (not asserted) if active_low else asserted


class PowerBridge:
    """Couples a sled BMC's GPIO to a blade's power state."""

    def __init__(
        self,
        gpio: GpioBackend,
        blade: Blade,
        config: BridgeConfig | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.gpio = gpio
        self.blade = blade
        self.config = config or BridgeConfig()
        self.config.pins.validate()
        self._clock = clock

        self._power_since: float | None = None
        self._power_consumed = False
        self._power_armed = False
        self._reset_since: float | None = None
        self._reset_consumed = False
        self._reset_armed = False
        self._running_since: float | None = None
        self._was_running: bool | None = None
        self._driven: dict[str, bool] = {}
        self.actions = 0

    # ---- outputs -------------------------------------------------------

    def _drive(self, pin: str, level: bool) -> None:
        """Write a pin only when its level actually changes.

        The BMC's firmware may legitimately be reading these constantly; there
        is no reason to hand the monitor a write every 200 ms to say nothing
        changed.
        """
        if self._driven.get(pin) is level:
            return
        self.gpio.set(pin, level)
        self._driven[pin] = level
        log.debug("drive %s = %s", pin, int(level))

    def _apply_pull_ups(self) -> None:
        """Hold the button lines at their idle level.

        This writes the external drive, not the pin: firmware driving the line
        as an output still wins, and the line returns here when released. The
        write is cached, so it costs one QMP round trip per line per
        connection rather than one per poll.
        """
        if not self.config.pull_up_buttons:
            return
        cfg = self.config
        self._drive(cfg.pins.power_out, _level(False, cfg.power_out_active_low))
        self._drive(cfg.pins.reset_out, _level(False, cfg.reset_out_active_low))

    def _publish_state(self, running: bool, now: float) -> None:
        cfg = self.config
        if running and self._running_since is None:
            self._running_since = now
        elif not running:
            self._running_since = None

        self._drive(cfg.pins.power_ok, _level(running, cfg.power_ok_active_low))

        posted = (
            running
            and self._running_since is not None
            and (now - self._running_since) >= cfg.post_complete_delay
        )
        self._drive(cfg.pins.post_complete, _level(posted, cfg.post_complete_active_low))

        if self._was_running is not None and self._was_running != running:
            log.info("blade is now %s", "on" if running else "off")
        self._was_running = running

    # ---- inputs --------------------------------------------------------

    def _handle_power(self, now: float, running: bool) -> None:
        cfg = self.config
        raw = self.gpio.get(cfg.pins.power_out)
        asserted = _asserted(raw, cfg.power_out_active_low)

        if not self._power_armed:
            if asserted:
                return
            self._power_armed = True
            log.debug("power line idle: armed")

        if asserted:
            if self._power_since is None:
                self._power_since = now
                self._power_consumed = False
                log.debug("power button asserted")
            elif not self._power_consumed and (now - self._power_since) >= cfg.long_press_seconds:
                # The four-second override: cut power while the line is still
                # held, and ignore the eventual release.
                log.info("power button held %.1fs: forcing off", now - self._power_since)
                self._power_consumed = True
                self.actions += 1
                self.blade.power_off(force=True)
            return

        if self._power_since is None:
            return

        held = now - self._power_since
        consumed = self._power_consumed
        self._power_since = None
        self._power_consumed = False
        if consumed:
            log.debug("power button released after override")
            return

        log.info("power button pressed for %.2fs", held)
        self.actions += 1
        if running:
            self.blade.power_off(force=False)
        else:
            self.blade.power_on()

    def _handle_reset(self, now: float, running: bool) -> None:
        cfg = self.config
        raw = self.gpio.get(cfg.pins.reset_out)
        asserted = _asserted(raw, cfg.reset_out_active_low)

        if not self._reset_armed:
            if asserted:
                return
            self._reset_armed = True
            log.debug("reset line idle: armed")

        if asserted:
            if self._reset_since is None:
                self._reset_since = now
                self._reset_consumed = False
                log.debug("reset asserted")
            return

        if self._reset_since is None:
            return
        self._reset_since = None
        if self._reset_consumed:
            return

        if running:
            log.info("reset asserted: restarting blade")
            self.actions += 1
            self.blade.reset()
        else:
            log.info("reset asserted while the blade is off: ignored")

    # ---- loop ----------------------------------------------------------

    def poll(self) -> None:
        """Run one iteration of the bridge."""
        now = self._clock()
        self._apply_pull_ups()
        running = self.blade.is_running()
        self._handle_power(now, running)
        # Re-read: a power action just above may have changed the answer, and
        # publishing a stale power-good would make the BMC's own state machine
        # oscillate for one interval.
        running = self.blade.is_running()
        self._handle_reset(now, running)
        self._publish_state(self.blade.is_running(), now)

    def status(self) -> BridgeStatus:
        """A snapshot of every pin and the blade, for the CLI."""
        cfg = self.config
        pins = {
            signal: PinState(pin=pin, level=int(bool(self.gpio.get(pin))))
            for signal, pin in (
                ("power_out", cfg.pins.power_out),
                ("reset_out", cfg.pins.reset_out),
                ("power_ok", cfg.pins.power_ok),
                ("post_complete", cfg.pins.post_complete),
            )
        }
        return BridgeStatus(
            blade_running=self.blade.is_running(),
            pins=pins,
            actions=self.actions,
        )

    def run(self, stop: threading.Event | None = None) -> None:
        """Poll until *stop* is set (or forever).

        Transport errors are logged and retried: a BMC that reboots, or a QMP
        socket that has not appeared yet, is an expected condition in a
        simulation, not a reason to exit.
        """
        stop = stop or threading.Event()
        log.info(
            "bridging %s -> blade (power=%s reset=%s power_ok=%s post=%s)",
            type(self.gpio).__name__,
            self.config.pins.power_out,
            self.config.pins.reset_out,
            self.config.pins.power_ok,
            self.config.pins.post_complete,
        )
        while not stop.is_set():
            try:
                self.poll()
            except Exception as e:  # the loop must outlive the BMC
                log.warning("poll failed: %s", e)
                self._driven.clear()
            stop.wait(self.config.poll_interval)
        log.info("bridge stopped")
