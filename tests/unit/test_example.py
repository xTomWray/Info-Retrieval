"""Tests for example.py. Delete alongside src/example.py."""

import pytest

from example import Point, add, clamp


class TestAdd:
    """Unit tests for the add() function."""

    @pytest.mark.parametrize(
        "a, b, expected",
        [
            (2, 3, 5),
            (-4, 4, 0),
            (0, 0, 0),
            (-1, -1, -2),
        ],
        ids=["positive", "cancels-to-zero", "both-zero", "both-negative"],
    )
    def test_returns_correct_sum(self, a: int, b: int, expected: int) -> None:
        # Act
        result = add(a, b)
        # Assert
        assert result == expected

    def test_is_commutative(self) -> None:
        # Property: add(a, b) == add(b, a)
        assert add(3, 7) == add(7, 3)


class TestClamp:
    """Unit tests for the clamp() function."""

    def test_returns_value_within_interval(self) -> None:
        assert clamp(5.0, 0.0, 10.0) == 5.0

    def test_clamps_below_lower_bound(self) -> None:
        assert clamp(-1.0, 0.0, 10.0) == 0.0

    def test_clamps_above_upper_bound(self) -> None:
        assert clamp(11.0, 0.0, 10.0) == 10.0

    def test_accepts_value_equal_to_lower_bound(self) -> None:
        assert clamp(0.0, 0.0, 10.0) == 0.0

    def test_accepts_value_equal_to_upper_bound(self) -> None:
        assert clamp(10.0, 0.0, 10.0) == 10.0

    def test_raises_value_error_when_low_exceeds_high(self) -> None:
        with pytest.raises(ValueError, match="Invalid interval"):
            clamp(5.0, high=3.0, low=7.0)


class TestPoint:
    """Unit tests for the Point value object."""

    def test_distance_to_self_is_zero(self) -> None:
        p = Point(1.0, 2.0)
        assert p.distance_to(p) == pytest.approx(0.0)

    def test_distance_satisfies_3_4_5_triangle(self) -> None:
        assert Point(0.0, 0.0).distance_to(Point(3.0, 4.0)) == pytest.approx(5.0)

    def test_distance_is_symmetric(self) -> None:
        p = Point(1.0, 2.0)
        q = Point(4.0, 6.0)
        assert p.distance_to(q) == pytest.approx(q.distance_to(p))

    def test_translate_returns_new_point(self) -> None:
        # Arrange
        origin = Point(1.0, 2.0)
        # Act
        moved = origin.translate(3.0, -1.0)
        # Assert
        assert moved == Point(4.0, 1.0)

    def test_translate_does_not_mutate_original(self) -> None:
        origin = Point(1.0, 2.0)
        origin.translate(99.0, 99.0)
        assert origin == Point(1.0, 2.0)

    def test_is_immutable(self) -> None:
        p = Point(1.0, 2.0)
        with pytest.raises(AttributeError):
            p.x = 99.0  # type: ignore[misc]
