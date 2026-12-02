// Example module demonstrating project conventions. Delete when starting real work.
//
// Shows:
//   - JSDoc with @param, @returns, @throws, and @example tags
//   - Readonly interface for value-object immutability
//   - Named constants instead of magic literals
//   - Input validation that throws on invalid arguments

/** Tolerance for floating-point comparisons in downstream consumers. */
export const DISTANCE_EPSILON = 1e-9;

/** An immutable 2D point using value semantics. */
export interface Point {
  readonly x: number;
  readonly y: number;
}

/**
 * Return the sum of two numbers.
 *
 * @param a - First operand.
 * @param b - Second operand.
 * @returns Sum of a and b.
 *
 * @example
 * add(2, 3);  // 5
 * add(-4, 4); // 0
 */
export function add(a: number, b: number): number {
  return a + b;
}

/**
 * Restrict a value to the closed interval [low, high].
 *
 * @param value - The value to clamp.
 * @param low   - Lower bound (inclusive).
 * @param high  - Upper bound (inclusive).
 * @returns value clamped to [low, high].
 * @throws {RangeError} If low > high (invalid interval).
 *
 * @example
 * clamp(5, 0, 10);  // 5
 * clamp(-1, 0, 10); // 0
 * clamp(11, 0, 10); // 10
 */
export function clamp(value: number, low: number, high: number): number {
  if (low > high) {
    throw new RangeError(`Invalid interval: low=${low} must be <= high=${high}`);
  }
  return Math.max(low, Math.min(value, high));
}

/**
 * Compute the Euclidean distance between two points.
 *
 * @param p - Source point.
 * @param q - Target point.
 * @returns Non-negative Euclidean distance between p and q.
 *
 * @example
 * distance({ x: 0, y: 0 }, { x: 3, y: 4 }); // 5
 * distance({ x: 1, y: 2 }, { x: 1, y: 2 }); // 0
 */
export function distance(p: Point, q: Point): number {
  return Math.sqrt((p.x - q.x) ** 2 + (p.y - q.y) ** 2);
}

/**
 * Return a new Point translated by (dx, dy).
 *
 * @param p  - Source point (not mutated).
 * @param dx - Displacement along the x-axis.
 * @param dy - Displacement along the y-axis.
 * @returns New Point at (p.x + dx, p.y + dy).
 *
 * @example
 * translate({ x: 1, y: 2 }, 3, -1); // { x: 4, y: 1 }
 */
export function translate(p: Point, dx: number, dy: number): Point {
  // Immutability: always return a new object, never mutate p.
  return { x: p.x + dx, y: p.y + dy };
}
