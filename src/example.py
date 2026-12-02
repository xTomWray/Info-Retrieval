"""Example module demonstrating project conventions. Delete when starting real work.

Shows:
- Google-style docstrings with Args / Returns / Raises sections
- Frozen dataclass for value-object immutability
- Input validation with specific exceptions (EAFP boundary guard)
- Named module-level constants instead of magic numbers
"""

import math
from dataclasses import dataclass

# Tolerance used by distance comparisons in downstream code.
_DISTANCE_EPSILON: float = 1e-9


def add(a: int, b: int) -> int:
    """Return the sum of two integers.

    Args:
        a: First operand.
        b: Second operand.

    Returns:
        Sum of a and b.
    """
    return a + b


def clamp(value: float, low: float, high: float) -> float:
    """Restrict a value to the closed interval [low, high].

    Args:
        value: The value to clamp.
        low: Lower bound (inclusive).
        high: Upper bound (inclusive).

    Returns:
        value if it lies within [low, high]; low if below; high if above.

    Raises:
        ValueError: If low > high (invalid interval).
    """
    if low > high:
        raise ValueError(f"Invalid interval: low={low} must be <= high={high}")
    return max(low, min(value, high))


@dataclass(frozen=True)
class Point:
    """An immutable 2D point using value semantics.

    Attributes:
        x: Horizontal coordinate.
        y: Vertical coordinate.
    """

    x: float
    y: float

    def distance_to(self, other: "Point") -> float:
        """Compute the Euclidean distance to another point.

        Args:
            other: Target point.

        Returns:
            Non-negative Euclidean distance between self and other.
        """
        return math.sqrt((self.x - other.x) ** 2 + (self.y - other.y) ** 2)

    def translate(self, dx: float, dy: float) -> "Point":
        """Return a new Point shifted by (dx, dy).

        Args:
            dx: Displacement along the x-axis.
            dy: Displacement along the y-axis.

        Returns:
            New Point at (self.x + dx, self.y + dy).
        """
        return Point(self.x + dx, self.y + dy)
