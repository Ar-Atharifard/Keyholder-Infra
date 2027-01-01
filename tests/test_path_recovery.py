from scripts.path_recovery import select, stalled


def test_switch_only_to_confirmed_routes():
    state = {}
    for now in (1000, 1060):
        assert select(0, [False, True, True], state, now) is None
    assert select(0, [False, True, True], state, 1120) == 1
    assert select(1, [False] * 3, state, 1180) is None
    for now in range(1200, 1620, 60):
        assert select(2, [True] * 3, state, now) is None
    assert select(2, [True] * 3, state, 1620) == 0


def test_one_link_at_a_time():
    paths = dict(frp="DOWN", forward="DOWN")
    profiles = {
        f"{i} | {t}": dict(healthy=False, failures=2) for i in range(3) for t in ("T2", "T3")
    }
    assert stalled(paths, {}, {}, 1000) is None
    assert stalled(paths, profiles, {}, 1000) == "frp"
    state = dict(frp=1000, restart=1000)
    assert stalled(paths, profiles, state, 1100) is None
    assert stalled(paths, profiles, state, 1200) == "forward"


def test_direct_last_and_no_rapid_failback():
    state = {"switched": 900}
    for t in (1000, 1060, 1120):
        target = select(1, [False, False, True], state, t)
    assert target == 2
    for t in range(1180, 1781, 60):
        assert select(2, [True, True, True], state, t) is None
    assert select(2, [True, True, True], state, 1840) == 0


def test_recovery_requires_all_profiles_to_fail_twice():
    profiles = {f"{i} | T3": dict(healthy=False, failures=2) for i in range(3)}
    assert stalled({"forward": "DOWN"}, profiles, {"forward": 800}, 1000) is None
    profiles["1 | T3"]["failures"] = 1
    assert stalled({"forward": "DOWN"}, profiles, {}, 1000) is None


def test_gate_accepts_domestic_traffic_when_foreign_initiation_fails():
    from scripts.path_recovery import combine

    assert combine([False, True, False], [False, False, True]) == [False, True, False]
    assert not any(combine([False, True, True], [False, False, False]))
    assert not any(combine([False, False, False], [True, True, True]))
