"""Command line entry point: ``ant-dircon-bridge``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import threading
import time

from . import __version__

log = logging.getLogger("ant_dircon_bridge")

EXIT_NO_STICK = 1
EXIT_STICK_LOST = 2

STICK_BUSY_HINT = (
    "Another program may be holding it: quit Garmin Express, Zwift, TrainerRoad, Logitech G HUB "
    "(its lghub_agent grabs ANT+ sticks) or any other app that talks to the stick."
)


def _help_pyusb_find_libusb() -> None:
    """On macOS, Homebrew's libusb is not on the default library search path; add it."""
    if sys.platform != "darwin":
        return
    extra = [d for d in ("/opt/homebrew/lib", "/usr/local/lib") if os.path.isdir(d)]
    current = [p for p in os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "").split(":") if p]
    os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = ":".join(current + [d for d in extra if d not in current])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="ant-dircon-bridge",
        description=(
            "Share an ANT+ FE-C smart trainer (and heart-rate strap) on your network as a "
            "Wahoo Direct Connect device, so apps that can't use ANT+ can control it."
        ),
    )
    ap.add_argument(
        "--fec-id", type=int, default=0, metavar="ID", help="trainer's ANT+ device id (default: first found)"
    )
    hr = ap.add_mutually_exclusive_group()
    hr.add_argument(
        "--hr-id", type=int, default=0, metavar="ID", help="heart-rate strap's ANT+ id (default: first found)"
    )
    hr.add_argument("--no-hr", action="store_true", help="don't look for a heart-rate strap")
    ap.add_argument("--name", default="ANT+ Bridge", help="name shown in the app (default: %(default)s)")
    ap.add_argument("--port", type=int, default=36866, help="TCP port (default: %(default)s)")
    ap.add_argument("--ip", help="address to advertise (default: this machine's LAN address)")
    ap.add_argument("--wait", action="store_true", help="wait for the stick, and start again if it is unplugged")
    ap.add_argument("--status-every", type=float, default=5.0, metavar="S", help="status line interval, 0 = off")
    ap.add_argument("--radio-stats", action="store_true", help="add per-channel radio counters to the status")
    ap.add_argument(
        "--scan", nargs="?", const=20.0, type=float, metavar="S", help="list ANT+ devices in range and exit"
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="log every app request")
    ap.add_argument("--ant-debug", metavar="FILE", help="write openant's DEBUG log to FILE")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return ap.parse_args(argv)


def setup_logging(args: argparse.Namespace) -> None:
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    ant_logger = logging.getLogger("openant")
    ant_logger.setLevel(logging.WARNING)
    if args.ant_debug:
        fh = logging.FileHandler(args.ant_debug, mode="w")
        fh.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(threadName)s %(name)s %(message)s", "%H:%M:%S"))
        fh.setLevel(logging.DEBUG)
        ant_logger.setLevel(logging.DEBUG)
        ant_logger.addHandler(fh)
        ant_logger.propagate = False
        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        ant_logger.addHandler(console)


class Bridge:
    """Keeps the network side up while the ANT+ side comes and goes."""

    def __init__(self, args: argparse.Namespace):
        from .dircon import DirconServer
        from .state import Controls, State

        self.args = args
        self.state = State()
        self.controls = Controls()
        self.server = DirconServer(self.state, self.controls)
        self.link = None

    # -- network side, in a background thread
    def start_network(self) -> None:
        ready = threading.Event()
        errors: list[BaseException] = []

        async def serve():
            try:
                srv = await asyncio.start_server(self.server.handle, host="0.0.0.0", port=self.args.port)
            except OSError as e:
                errors.append(e)
                ready.set()
                return
            ready.set()
            tasks = [asyncio.create_task(self.server.notifier())]
            if self.args.status_every > 0:
                tasks.append(asyncio.create_task(self.reporter()))
            async with srv:
                await srv.serve_forever()

        threading.Thread(target=lambda: asyncio.run(serve()), name="dircon", daemon=True).start()
        ready.wait(5)
        if errors:
            raise SystemExit(f"Cannot listen on port {self.args.port}: {errors[0]}")

    async def reporter(self) -> None:
        while True:
            await asyncio.sleep(self.args.status_every)
            s = self.state.snapshot()
            with self.state.lock:
                target = self.state.target
            trainer = "ok" if self.state.trainer_alive() else "SILENT"
            log.info(
                "trainer %-6s  %4d W  %3d rpm  %5.1f km/h  HR %3s  target %s  apps %d",
                trainer,
                s.power,
                s.cadence,
                s.speed_ms * 3.6,
                s.hr or "--",
                target,
                len(self.server.clients),
            )
            if self.args.radio_stats and self.link is not None:
                log.info("radio   %s", self.link.radio_line())

    # -- ANT+ side, in the main thread
    def run_ant(self) -> int:
        """Open the stick and run the ANT+ side until it stops; returns the exit code."""
        opener = StickOpener(self.args)
        while True:
            if self.args.wait:
                wait_for_stick()
            opened = opener.open(self.state, self.controls)
            if isinstance(opened, int):
                return opened
            if opened is None:
                continue
            self.link = opened
            code = self._run_link(opened)
            if code is not None:
                return code
            opener.warned = False

    def _run_link(self, link) -> int | None:
        """Run until the link stops: an exit code, or None to open the stick again."""
        hr = "" if self.args.no_hr else " and heart-rate strap"
        log.info("ANT+ stick open; looking for the trainer%s", hr)
        try:
            link.run()
        finally:
            link.stop()
        if not link.stick_lost.is_set():
            return 0
        if not self.args.wait:
            log.error("Plug the stick back in and start the bridge again (or use --wait).")
            return EXIT_STICK_LOST
        return None


def wait_for_stick(poll_s: float = 2.0) -> None:
    from .ant import stick_present

    if stick_present():
        return
    log.info("waiting for the ANT+ stick to be plugged in...")
    while not stick_present():
        time.sleep(poll_s)
    time.sleep(2)  # let the OS finish setting it up


class StickOpener:
    """Opens the ANT+ link, deciding per failure whether to retry or give up."""

    MAX_UNANSWERED = 5

    def __init__(self, args: argparse.Namespace, sleep=time.sleep):
        self.args = args
        self.sleep = sleep
        self.unanswered = 0
        self.warned = False

    def open(self, state, controls):
        """An AntLink, an exit code to give up with, or None to try again."""
        from openant.base.driver import DriverNotFound
        from openant.easy.exception import AntException
        from usb.core import USBError

        from .ant import AntLink

        hr_id = None if self.args.no_hr else self.args.hr_id
        try:
            link = AntLink(state, controls, self.args.fec_id, hr_id)
        except AntException as e:
            return self.unanswered_stick(e)
        except (DriverNotFound, USBError) as e:
            return self.unavailable_stick(e)
        self.unanswered = 0
        return link

    def unanswered_stick(self, error: Exception) -> int | None:
        # The stick is there but didn't answer, typically just after another program let go of it.
        self.unanswered += 1
        if self.unanswered >= self.MAX_UNANSWERED:
            log.error("The ANT+ stick isn't answering (%s). Unplug it and plug it back in.", error)
            return EXIT_NO_STICK
        log.warning("The ANT+ stick didn't answer (%s); trying again", error)
        self.sleep(2)
        return None

    def unavailable_stick(self, error: Exception) -> int | None:
        reason = str(error) or "not found"
        if not self.args.wait:
            log.error("No usable ANT+ stick found (%s). %s", reason, STICK_BUSY_HINT)
            return EXIT_NO_STICK
        if not self.warned:
            log.warning("Can't open the ANT+ stick yet (%s). %s", reason, STICK_BUSY_HINT)
            self.warned = True
        self.sleep(5)
        return None


def main(argv: list[str] | None = None) -> int:
    _help_pyusb_find_libusb()
    args = parse_args(argv)
    setup_logging(args)

    if args.scan is not None:
        from .scan import scan

        scan(args.scan)
        return 0

    from .mdns import Advertisement

    bridge = Bridge(args)
    bridge.start_network()
    ad = Advertisement(args.name, args.port, ip=args.ip, serial=str(args.fec_id or 1))
    ad.start()
    log.info(
        "'%s' is on the network at %s:%d: pair it in your app under LAN / Direct Connect", args.name, ad.ip, args.port
    )
    try:
        return bridge.run_ant()
    except KeyboardInterrupt:
        return 0
    finally:
        log.info("stopping")
        ad.stop()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
