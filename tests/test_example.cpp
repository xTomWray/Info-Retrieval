// Tests for example. Delete alongside src/example.cpp and include/example.hpp.
#include "example.hpp"

#include <gtest/gtest.h>

// ── add() ─────────────────────────────────────────────────────────────────────

TEST(Add, ReturnsSumOfPositiveIntegers) {
    EXPECT_EQ(example::add(2, 3), 5);
}

TEST(Add, ReturnsSumWhenOperandsCancelToZero) {
    EXPECT_EQ(example::add(-4, 4), 0);
}

TEST(Add, ReturnsSumOfBothZero) {
    EXPECT_EQ(example::add(0, 0), 0);
}

TEST(Add, IsCommutative) {
    EXPECT_EQ(example::add(3, 7), example::add(7, 3));
}

// ── clamp() ───────────────────────────────────────────────────────────────────

TEST(Clamp, ReturnsValueWhenWithinInterval) {
    EXPECT_DOUBLE_EQ(example::clamp(5.0, 0.0, 10.0), 5.0);
}

TEST(Clamp, ReturnsLowWhenValueIsBelowInterval) {
    EXPECT_DOUBLE_EQ(example::clamp(-1.0, 0.0, 10.0), 0.0);
}

TEST(Clamp, ReturnsHighWhenValueIsAboveInterval) {
    EXPECT_DOUBLE_EQ(example::clamp(11.0, 0.0, 10.0), 10.0);
}

TEST(Clamp, AcceptsValueEqualToLowerBound) {
    EXPECT_DOUBLE_EQ(example::clamp(0.0, 0.0, 10.0), 0.0);
}

TEST(Clamp, AcceptsValueEqualToUpperBound) {
    EXPECT_DOUBLE_EQ(example::clamp(10.0, 0.0, 10.0), 10.0);
}

TEST(Clamp, ThrowsInvalidArgumentWhenLowExceedsHigh) {
    EXPECT_THROW(example::clamp(5.0, 7.0, 3.0), std::invalid_argument);
}

// ── distance() ────────────────────────────────────────────────────────────────

TEST(Distance, ReturnsZeroForSamePoint) {
    EXPECT_DOUBLE_EQ(example::distance({1.0, 2.0}, {1.0, 2.0}), 0.0);
}

TEST(Distance, ReturnsFiveForThreeFourFiveTriangle) {
    EXPECT_NEAR(example::distance({0.0, 0.0}, {3.0, 4.0}), 5.0, example::kDistanceEpsilon);
}

TEST(Distance, IsSymmetric) {
    const example::Point p{1.0, 2.0};
    const example::Point q{4.0, 6.0};
    EXPECT_DOUBLE_EQ(example::distance(p, q), example::distance(q, p));
}

// ── translate() ───────────────────────────────────────────────────────────────

TEST(Translate, ShiftsPointByGivenDeltas) {
    constexpr example::Point origin{1.0, 2.0};
    constexpr example::Point moved{example::translate(origin, 3.0, -1.0)};
    EXPECT_DOUBLE_EQ(moved.x, 4.0);
    EXPECT_DOUBLE_EQ(moved.y, 1.0);
}

TEST(Translate, IsEvaluatedAtCompileTime) {
    // translate() is constexpr: this must compile, proving no runtime cost.
    static_assert(example::translate({0.0, 0.0}, 1.0, 2.0).x == 1.0);
    static_assert(example::translate({0.0, 0.0}, 1.0, 2.0).y == 2.0);
}
