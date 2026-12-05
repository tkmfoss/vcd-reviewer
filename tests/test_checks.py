from vcdreviewer.checks import rising_edges


def test_initial_value_is_not_a_rising_edge():
    changes = [
        (0, "1"),
        (10, "0"),
        (20, "1"),
    ]

    result = rising_edges(changes)

    assert result == [20]