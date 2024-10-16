"""Unit tests for the sled BMC power bridge.

No QEMU and no BMC: the GPIO backend and the blade are fakes, and the clock is
injected, so the ATX button semantics can be driven through in a few
microseconds and asserted exactly.
"""

from __future__ import annotations

import pytest

from cnuas_tools.sledbmc.blade import Blade
from cnuas_tools.sledbmc.bridge import BridgeConfig, PinMap, PowerBridge
from cnuas_tools.sledbmc.gpio import GpioBackend, validate_pin

PINS = PinMap()


class FakeGpio(GpioBackend):
    """A pin model with the same two layers QEMU's aspeed GPIO has.

    ``set`` is the external drive, which is what the pin reads while firmware
    leaves it an input. ``drive`` is firmware driving the pin as an output,
    which wins until it is released. An AST2600 out of reset presents every
    pin low, so that is where this starts.
    """

    def __init__(self) -> None:
        self.external: dict[str, bool] = {
            PINS.power_out: False,
            PINS.reset_out: False,
            PINS.power_ok: False,
            PINS.post_complete: False,
        }
        self.driven: dict[str, bool] = {}
        self.writes: list[tuple[str, bool]] = []

    def get(self, pin: str) -> bool:
        if pin in self.driven:
            return self.driven[pin]
        return self.external[pin]

    def set(self, pin: str, level: bool) -> None:
        self.external[pin] = level
        self.writes.append((pin, level))

    # Firmware side, used by the tests.
    def drive(self, pin: str, level: bool) -> None:
        self.driven[pin] = level

    def release(self, pin: str) -> None:
        self.driven.pop(pin, None)


class FakeBlade(Blade):
    def __init__(self, running: bool = False) -> None:
        self.running = running
        self.calls: list[str] = []

    def is_running(self) -> bool:
        return self.running

    def power_on(self) -> None:
        self.calls.append("on")
        self.running = True

    def power_off(self, *, force: bool = False) -> None:
        self.calls.append("force_off" if force else "off")
        self.running = False

    def reset(self) -> None:
        self.calls.append("reset")
        self.running = True


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def rig():
    gpio = FakeGpio()
    blade = FakeBlade()
    clock = Clock()
    bridge = PowerBridge(gpio, blade, BridgeConfig(), clock=clock)
    return gpio, blade, clock, bridge


def press(gpio: FakeGpio, pin: str = PINS.power_out) -> None:
    gpio.drive(pin, False)  # active low


def release(gpio: FakeGpio, pin: str = PINS.power_out) -> None:
    gpio.release(pin)


# ---- pin map -----------------------------------------------------------


def test_validate_pin_accepts_aspeed_names() -> None:
    assert validate_pin("gpioA0") == "gpioA0"
    assert validate_pin("gpioAA7") == "gpioAA7"


@pytest.mark.parametrize("bad", ["gpio", "gpioA8", "A0", "gpioa0", "gpioA10"])
def test_validate_pin_rejects_nonsense(bad: str) -> None:
    with pytest.raises(ValueError):
        validate_pin(bad)


def test_pin_map_rejects_duplicates() -> None:
    with pytest.raises(ValueError, match="same pin twice"):
        PinMap(power_out="gpioE0", reset_out="gpioE0").validate()


# ---- power button ------------------------------------------------------


def test_idle_does_nothing(rig) -> None:
    _gpio, blade, _clock, bridge = rig
    for _ in range(5):
        bridge.poll()
    assert blade.calls == []


def test_short_press_powers_on(rig) -> None:
    gpio, blade, clock, bridge = rig
    bridge.poll()
    press(gpio)
    bridge.poll()
    clock.advance(0.3)
    release(gpio)
    bridge.poll()
    assert blade.calls == ["on"]
    assert blade.running is True


def test_short_press_when_running_requests_graceful_off(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    bridge.poll()
    press(gpio)
    bridge.poll()
    clock.advance(0.3)
    release(gpio)
    bridge.poll()
    assert blade.calls == ["off"]


def test_long_hold_forces_off_while_still_held(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    bridge.poll()
    press(gpio)
    bridge.poll()
    clock.advance(4.5)
    bridge.poll()
    assert blade.calls == ["force_off"]
    # The release must not be read as a second, short press.
    release(gpio)
    clock.advance(0.2)
    bridge.poll()
    assert blade.calls == ["force_off"]


def test_press_shorter_than_long_press_is_not_an_override(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    bridge.poll()
    press(gpio)
    bridge.poll()
    clock.advance(3.9)
    bridge.poll()
    assert blade.calls == []
    release(gpio)
    bridge.poll()
    assert blade.calls == ["off"]


def test_two_presses_toggle(rig) -> None:
    gpio, blade, clock, bridge = rig
    bridge.poll()
    for _ in range(2):
        press(gpio)
        bridge.poll()
        clock.advance(0.3)
        release(gpio)
        bridge.poll()
        clock.advance(1.0)
    assert blade.calls == ["on", "off"]


def test_active_high_polarity_is_honoured() -> None:
    gpio = FakeGpio()
    blade = FakeBlade()
    clock = Clock()
    bridge = PowerBridge(gpio, blade, BridgeConfig(power_out_active_low=False), clock=clock)
    bridge.poll()
    assert blade.calls == []
    gpio.drive(PINS.power_out, True)
    bridge.poll()
    clock.advance(0.3)
    gpio.release(PINS.power_out)
    bridge.poll()
    assert blade.calls == ["on"]


# ---- reset -------------------------------------------------------------


def test_reset_pulse_restarts_a_running_blade(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    bridge.poll()
    press(gpio, PINS.reset_out)
    bridge.poll()
    clock.advance(0.3)
    release(gpio, PINS.reset_out)
    bridge.poll()
    assert blade.calls == ["reset"]


def test_reset_on_a_stopped_blade_is_ignored(rig) -> None:
    gpio, blade, clock, bridge = rig
    bridge.poll()
    press(gpio, PINS.reset_out)
    bridge.poll()
    clock.advance(0.3)
    release(gpio, PINS.reset_out)
    bridge.poll()
    assert blade.calls == []


# ---- feedback ----------------------------------------------------------


def test_power_ok_follows_the_blade(rig) -> None:
    gpio, blade, _clock, bridge = rig
    bridge.poll()
    assert gpio.get(PINS.power_ok) is False
    blade.running = True
    bridge.poll()
    assert gpio.get(PINS.power_ok) is True
    blade.running = False
    bridge.poll()
    assert gpio.get(PINS.power_ok) is False


def test_post_complete_asserts_only_after_the_delay(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    bridge.poll()
    # Active low: high means not yet complete.
    assert gpio.get(PINS.post_complete) is True
    clock.advance(4.0)
    bridge.poll()
    assert gpio.get(PINS.post_complete) is True
    clock.advance(1.5)
    bridge.poll()
    assert gpio.get(PINS.post_complete) is False


def test_post_complete_deasserts_when_the_blade_stops(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    bridge.poll()
    clock.advance(6.0)
    bridge.poll()
    assert gpio.get(PINS.post_complete) is False
    blade.running = False
    bridge.poll()
    assert gpio.get(PINS.post_complete) is True
    assert gpio.get(PINS.power_ok) is False


def test_outputs_are_written_only_on_change(rig) -> None:
    gpio, _blade, _clock, bridge = rig
    bridge.poll()
    first = len(gpio.writes)
    for _ in range(10):
        bridge.poll()
    assert len(gpio.writes) == first


def test_power_ok_reflects_the_action_taken_in_the_same_poll(rig) -> None:
    gpio, blade, clock, bridge = rig
    bridge.poll()
    press(gpio)
    bridge.poll()
    clock.advance(0.3)
    release(gpio)
    bridge.poll()
    assert blade.calls == ["on"]
    assert gpio.get(PINS.power_ok) is True


# ---- resilience --------------------------------------------------------


def test_run_survives_a_failing_backend() -> None:
    class Flaky(FakeGpio):
        def __init__(self) -> None:
            super().__init__()
            self.reads = 0

        def get(self, pin: str) -> bool:
            self.reads += 1
            if self.reads == 1:
                raise RuntimeError("monitor went away")
            return super().get(pin)

    import threading

    gpio = Flaky()
    blade = FakeBlade()
    stop = threading.Event()
    config = BridgeConfig(poll_interval=0.0)
    bridge = PowerBridge(gpio, blade, config)

    polls = {"n": 0}
    original = bridge.poll

    def counting_poll() -> None:
        polls["n"] += 1
        if polls["n"] >= 3:
            stop.set()
        original()

    bridge.poll = counting_poll  # type: ignore[method-assign]
    bridge.run(stop)
    assert polls["n"] >= 3


# ---- arming ------------------------------------------------------------


def test_a_line_asserted_at_startup_is_not_a_press(rig) -> None:
    """A cold QEMU machine presents every pin low, which under active-low
    reads as a button held down. That is the machine's reset state, not an
    operator, and acting on it would power-cycle a blade nobody touched."""
    gpio, blade, clock, bridge = rig
    press(gpio)
    press(gpio, PINS.reset_out)
    bridge.poll()
    clock.advance(10.0)
    bridge.poll()
    assert blade.calls == []


def test_a_line_arms_once_it_has_been_seen_idle(rig) -> None:
    gpio, blade, clock, bridge = rig
    press(gpio)
    bridge.poll()
    clock.advance(10.0)
    bridge.poll()
    assert blade.calls == []

    release(gpio)
    bridge.poll()
    press(gpio)
    bridge.poll()
    clock.advance(0.3)
    release(gpio)
    bridge.poll()
    assert blade.calls == ["on"]


def test_reset_arms_independently_of_power(rig) -> None:
    gpio, blade, clock, bridge = rig
    blade.running = True
    press(gpio, PINS.reset_out)
    bridge.poll()
    release(gpio, PINS.reset_out)
    bridge.poll()
    assert blade.calls == []

    press(gpio, PINS.reset_out)
    bridge.poll()
    clock.advance(0.2)
    release(gpio, PINS.reset_out)
    bridge.poll()
    assert blade.calls == ["reset"]


# ---- pull-ups ----------------------------------------------------------


def test_the_bridge_supplies_the_missing_pull_ups(rig) -> None:
    """A cold machine presents both button lines low. The platform's pull-ups
    are what make them idle high; nothing in the emulator provides them, so the
    bridge does."""
    gpio, _blade, _clock, bridge = rig
    assert gpio.get(PINS.power_out) is False
    bridge.poll()
    assert gpio.get(PINS.power_out) is True
    assert gpio.get(PINS.reset_out) is True


def test_firmware_overrides_the_pull_up_and_release_restores_it(rig) -> None:
    gpio, blade, clock, bridge = rig
    bridge.poll()
    gpio.drive(PINS.power_out, False)
    assert gpio.get(PINS.power_out) is False
    bridge.poll()
    clock.advance(0.3)
    gpio.release(PINS.power_out)
    assert gpio.get(PINS.power_out) is True
    bridge.poll()
    assert blade.calls == ["on"]


def test_pull_ups_can_be_turned_off(rig) -> None:
    gpio, blade, clock, bridge = rig
    bridge.config.pull_up_buttons = False
    bridge.poll()
    assert gpio.get(PINS.power_out) is False
    # Without them the line reads asserted, and arming keeps that from
    # becoming a phantom press.
    clock.advance(30.0)
    bridge.poll()
    assert blade.calls == []


def test_pull_ups_are_re_applied_after_a_reconnect(rig) -> None:
    gpio, _blade, _clock, bridge = rig
    bridge.poll()
    writes = len(gpio.writes)
    # A dropped connection is what clears the write cache.
    bridge._driven.clear()
    gpio.external[PINS.power_out] = False
    bridge.poll()
    assert gpio.get(PINS.power_out) is True
    assert len(gpio.writes) > writes
