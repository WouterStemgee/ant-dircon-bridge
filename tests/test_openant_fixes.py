import logging
import threading
import time

from ant_dircon_bridge.openant_fixes import (
    EV_CHANNEL_COLLISION,
    EV_RX_FAIL,
    EV_RX_FAIL_GO_TO_SEARCH,
    EV_TX,
    RadioStats,
    StickLostFilter,
)


def test_stick_lost_flood_is_dropped_and_reported_once():
    lost = threading.Event()
    calls = []
    logger = logging.getLogger("test.openant.base.ant")
    flt = StickLostFilter(lost, lambda: calls.append(1))
    logger.addFilter(flt)
    try:
        record = logger.makeRecord(logger.name, logging.WARNING, __file__, 1, "%s, %r", ("USBError", (5, "I/O")), None)
        assert flt.filter(record)  # other USB errors still get logged
        for _ in range(10_000):
            record = logger.makeRecord(
                logger.name, logging.WARNING, __file__, 1, "%s, %r", ("USBError", (19, "No such device")), None
            )
            assert not flt.filter(record)
        deadline = time.time() + 2
        while not calls and time.time() < deadline:
            time.sleep(0.01)
        assert calls == [1] and lost.is_set()
    finally:
        logger.removeFilter(flt)


def test_radio_stats_count_and_reset():
    stats = RadioStats()
    assert stats.on_event(1, EV_RX_FAIL)  # swallowed
    assert stats.on_event(1, EV_TX)
    assert stats.on_event(1, EV_CHANNEL_COLLISION)
    assert not stats.on_event(1, EV_RX_FAIL_GO_TO_SEARCH)  # openant still handles it
    stats.count(1, "rx")
    assert stats.take(1) == {"fail": 1, "coll": 1, "search": 1, "rx": 1}
    assert stats.take(1) == {}
