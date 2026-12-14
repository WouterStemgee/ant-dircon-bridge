import threading

import pytest

from ant_dircon_bridge.commands import KEEPALIVE_S, RETRY_S, CommandWorker
from ant_dircon_bridge.fec import Command
from ant_dircon_bridge.state import Controls, State


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def rig():
    clock = Clock()
    state = State(clock=clock)
    controls = Controls()
    sent = []
    result = {"ok": True}

    def send(command):
        sent.append(command)
        return result["ok"]

    worker = CommandWorker(controls, state, send, threading.Event(), clock=clock)
    return clock, state, controls, worker, sent, result


def alive(state, clock):
    state.update_power(100, 80)  # trainer data just arrived


def test_holds_commands_while_trainer_silent(rig):
    clock, state, controls, worker, sent, _ = rig
    controls.target_power(150)
    worker.step(timeout=0)
    assert sent == []
    alive(state, clock)
    worker.step(timeout=0)
    assert sent == [Command.target_power(150)]
    assert state.target == "ERG 150 W"


def test_burst_collapses_to_newest(rig):
    clock, state, controls, worker, sent, _ = rig
    alive(state, clock)
    for watts in (100, 101, 102, 103):
        controls.target_power(watts)
    worker.step(timeout=0)
    assert sent == [Command.target_power(103)]


def test_unchanged_command_only_resent_as_keepalive(rig):
    clock, state, controls, worker, sent, _ = rig
    alive(state, clock)
    controls.target_power(120)
    worker.step(timeout=0)
    controls.target_power(120)
    worker.step(timeout=0)
    assert len(sent) == 1
    clock.now += KEEPALIVE_S + 1
    alive(state, clock)
    worker.step(timeout=0)
    assert len(sent) == 2


def test_unconfirmed_command_retries_after_delay(rig):
    clock, state, controls, worker, sent, result = rig
    alive(state, clock)
    result["ok"] = False
    controls.target_power(120)
    worker.step(timeout=0)
    worker.step(timeout=0)
    assert len(sent) == 1  # not straight away
    clock.now += RETRY_S
    alive(state, clock)
    result["ok"] = True
    worker.step(timeout=0)
    assert len(sent) == 2 and state.target == "ERG 120 W"


def test_new_request_is_not_delayed_by_a_retry(rig):
    clock, state, controls, worker, sent, result = rig
    alive(state, clock)
    result["ok"] = False
    controls.target_power(120)
    worker.step(timeout=0)
    controls.target_power(130)
    worker.step(timeout=0)
    assert sent[-1] == Command.target_power(130)


def test_resumes_last_target_after_restart(rig):
    clock, state, controls, _, sent, _ = rig
    controls.target_power(140)
    controls.queue.get_nowait()  # the old worker took it before the stick was unplugged
    worker = CommandWorker(controls, state, lambda c: sent.append(c) or True, threading.Event(), clock=clock)
    alive(state, clock)
    worker.step(timeout=0)
    assert sent == [Command.target_power(140)]


def test_send_exception_counts_as_unconfirmed(rig):
    clock, state, controls, _, _, _ = rig

    def boom(command):
        raise OSError("usb gone")

    worker = CommandWorker(controls, state, boom, threading.Event(), clock=clock)
    alive(state, clock)
    controls.target_power(100)
    worker.step(timeout=0)
    assert worker.retry_at == clock.now + RETRY_S
