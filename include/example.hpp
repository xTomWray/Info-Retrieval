/// @file example.hpp
/// @brief Example header demonstrating project conventions.
///        Delete this file and src/example.cpp when starting real work.
///
/// Shows:
///   - Doxygen comments (@brief, @param, @return)
///   - constexpr + noexcept on pure mathematical functions (F.4, F.6)
///   - [[nodiscard]] to prevent silently discarding return values (I.4)
///   - Aggregate struct for a value object (C.2)
///   - Named constants instead of magic literals (ES.45)
#pragma once

#include <stdexcept>

namespace example {

// ── Constants ────────────────────────────────────────────────────────────────

/// Tolerance used for near-zero distance comparisons.
inline constexpr double kDistanceEpsilon{1e-9};

// ── Value types ───────────────────────────────────────────────────────────────

/// @brief An immutable 2D point with value semantics.
///
/// Declared as a simple aggregate so the compiler generates all special
/// members (Rule of Zero, C.20). All fields are const to enforce immutability.
struct Point {
    const double x;  ///< Horizontal coordinate.
    const double y;  ///< Vertical coordinate.
};

// ── Functions ─────────────────────────────────────────────────────────────────

/// @brief Return the sum of two integers.
///
/// @param[in] a  First operand.
/// @param[in] b  Second operand.
/// @return Sum of a and b.
[[nodiscard]] constexpr int add(int a, int b) noexcept;

/// @brief Restrict a value to the closed interval [low, high].
///
/// @param[in] value  Value to clamp.
/// @param[in] low    Lower bound (inclusive).
/// @param[in] high   Upper bound (inclusive).
/// @return value clamped to [low, high].
/// @throws std::invalid_argument if low > high.
[[nodiscard]] constexpr double clamp(double value, double low, double high);

/// @brief Compute the Euclidean distance between two 2D points.
///
/// @param[in] p  Source point.
/// @param[in] q  Target point.
/// @return Non-negative Euclidean distance between p and q.
[[nodiscard]] double distance(Point p, Point q) noexcept;

/// @brief Return a new Point translated by (dx, dy).
///
/// @param[in] p   Source point (not modified).
/// @param[in] dx  Displacement along the x-axis.
/// @param[in] dy  Displacement along the y-axis.
/// @return New Point at (p.x + dx, p.y + dy).
[[nodiscard]] constexpr Point translate(Point p, double dx, double dy) noexcept;

// ── Inline / constexpr definitions ───────────────────────────────────────────

constexpr int add(int a, int b) noexcept {
    return a + b;
}

constexpr double clamp(double value, double low, double high) {
    if (low > high) {
        throw std::invalid_argument{"clamp: low must be <= high"};
    }
    return value < low ? low : (value > high ? high : value);
}

constexpr Point translate(Point p, double dx, double dy) noexcept {
    return Point{p.x + dx, p.y + dy};
}

}  // namespace example
