from ant_dircon_bridge.fec import REQUEST_COMMAND_STATUS, Command, confirms


def test_target_power_page_uses_quarter_watts():
    assert Command.target_power(92).page() == [0x31, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x70, 0x01]  # 368 = 0x170


def test_target_power_is_clamped():
    assert Command.target_power(-10).args == (0,)
    assert Command.target_power(5000).args == (1500,)


def test_track_resistance_page_offsets_grade_and_scales_crr():
    page = Command.track(0.2, 0.004).page()
    raw_grade = page[5] | page[6] << 8
    assert page[0] == 0x33
    assert raw_grade == 20020  # (0.2 % + 200 %) / 0.01 %
    assert page[7] == 80  # 0.004 / 0.00005


def test_track_resistance_without_crr_uses_trainer_default():
    assert Command.track(-3.0, 0).page()[7] == 0xFF


def test_basic_resistance_page_uses_half_percent():
    assert Command.basic(40).page()[7] == 80


def test_equal_requests_are_equal_commands():
    assert Command.track(0.21, 0.00401) == Command.track(0.2, 0.004)
    assert Command.target_power(100) != Command.target_power(101)


def test_labels():
    assert Command.target_power(150).label == "ERG 150 W"
    assert Command.track(-2.5, 0.004).label == "SIM -2.5%"


def test_status_page_confirms_matching_command():
    page = Command.target_power(92).page()
    status = [0x47, 0x31, 7, 0, 0xFF, 0xFF, 0x70, 0x01]
    assert confirms(status, page)
    assert confirms([0x47, 0x31, 7, 4, 0xFF, 0xFF, 0x70, 0x01], page)  # pending also counts


def test_status_page_rejects_other_command_failure_or_value():
    page = Command.target_power(92).page()
    assert not confirms([0x47, 0x33, 7, 0, 0xFF, 0xFF, 0x70, 0x01], page)  # other page
    assert not confirms([0x47, 0x31, 7, 1, 0xFF, 0xFF, 0x70, 0x01], page)  # failed
    assert not confirms([0x47, 0x31, 7, 0, 0xFF, 0xFF, 0x74, 0x01], page)  # old target
    assert not confirms([0x10, 0x31, 7, 0, 0xFF, 0xFF, 0x70, 0x01], page)  # not page 71


def test_request_asks_for_command_status_page():
    assert REQUEST_COMMAND_STATUS[0] == 0x46 and REQUEST_COMMAND_STATUS[6] == 0x47
