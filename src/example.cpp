#include "example.hpp"

#include <cmath>

namespace example {

// distance() cannot be constexpr because std::sqrt is not constexpr in C++17.
// It is marked noexcept: sqrt of a non-negative value never throws.
double distance(Point p, Point q) noexcept {
    const double dx{p.x - q.x};
    const double dy{p.y - q.y};
    return std::sqrt(dx * dx + dy * dy);
}

}  // namespace example
