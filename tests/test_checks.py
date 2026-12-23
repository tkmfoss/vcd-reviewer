from vcdreviewer.checks import (
    rising_edges,
    new_signal_stats,
    update_signal_stats,
)


def test_initial_value_is_not_a_rising_edge():
    changes = [
        (0, "1"),
        (10, "0"),
        (20, "1"),
    ]

    result = rising_edges(changes)

    assert result == [20]


def get_glitch_count(duration, limit=5):
    stats = new_signal_stats()

    update_signal_stats(stats, 0, "0", limit)
    update_signal_stats(stats, duration, "1", limit)

    return stats["glitch_count"]


def test_pulse_shorter_than_threshold_is_glitch():
    assert get_glitch_count(4) == 1


def test_pulse_equal_to_threshold_is_not_glitch():
    assert get_glitch_count(5) == 0


def test_pulse_longer_than_threshold_is_not_glitch():
    assert get_glitch_count(6) == 0

def test_clock_cycles_are_classified_by_expected_period():
    stats = new_signal_stats(period=10, tolerance=1)

    changes = [
        (0, "0"),
        (1, "1"),
        (5, "0"),
        (9, "1"),
        (14, "0"),
        (21, "1"),
        (26, "0"),
        (30, "1"),
    ]

    for time, value in changes:
        update_signal_stats(stats, time, value)

    assert stats["short_cycle_count"] == 1
    assert stats["long_cycle_count"] == 1
    assert stats["normal_cycle_count"] == 1

    assert stats["min_cycle_period"] == 8
    assert stats["max_cycle_period"] == 12


def test_initial_high_value_is_not_counted_as_a_rising_edge():
    stats = new_signal_stats(period=10)

    changes = [
        (0, "1"),
        (5, "0"),
        (10, "1"),
        (15, "0"),
        (20, "1"),
    ]

    for time, value in changes:
        update_signal_stats(stats, time, value)

    assert stats["rising_edge_count"] == 2
    assert stats["normal_cycle_count"] == 1


def test_incomplete_clock_cycle_is_not_counted():
    stats = new_signal_stats(period=10)

    changes = [
        (0, "0"),
        (5, "1"),
        (10, "0"),
        (15, "1"),
        (18, "0"),
    ]

    for time, value in changes:
        update_signal_stats(stats, time, value)

    assert stats["normal_cycle_count"] == 1
    assert stats["short_cycle_count"] == 0
    assert stats["long_cycle_count"] == 0


def test_clock_cycles_at_tolerance_boundaries_are_normal():
    stats = new_signal_stats(period=10, tolerance=1)

    changes = [
        (0, "0"),
        (1, "1"),
        (5, "0"),
        (10, "1"),
        (15, "0"),
        (20, "1"),
        (25, "0"),
    ]

    for time, value in changes:
        update_signal_stats(stats, time, value)

    assert stats["normal_cycle_count"] == 2
    assert stats["short_cycle_count"] == 0
    assert stats["long_cycle_count"] == 0