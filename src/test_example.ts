// Tests for example.ts. Delete alongside src/example.ts.

import { describe, expect, it } from "vitest";
import { add, clamp, distance, translate } from "./example.js";

describe("add", () => {
  it.each([
    [2, 3, 5],
    [-4, 4, 0],
    [0, 0, 0],
    [-1, -1, -2],
  ])("add(%i, %i) returns %i", (a, b, expected) => {
    expect(add(a, b)).toBe(expected);
  });

  it("is commutative", () => {
    expect(add(3, 7)).toBe(add(7, 3));
  });
});

describe("clamp", () => {
  it("returns value when it lies within the interval", () => {
    expect(clamp(5, 0, 10)).toBe(5);
  });

  it("returns low when value is below the interval", () => {
    expect(clamp(-1, 0, 10)).toBe(0);
  });

  it("returns high when value is above the interval", () => {
    expect(clamp(11, 0, 10)).toBe(10);
  });

  it("accepts value equal to lower bound", () => {
    expect(clamp(0, 0, 10)).toBe(0);
  });

  it("accepts value equal to upper bound", () => {
    expect(clamp(10, 0, 10)).toBe(10);
  });

  it("throws RangeError when low exceeds high", () => {
    expect(() => clamp(5, 7, 3)).toThrow(RangeError);
    expect(() => clamp(5, 7, 3)).toThrow("Invalid interval");
  });
});

describe("distance", () => {
  it("returns 0 for the same point", () => {
    expect(distance({ x: 1, y: 2 }, { x: 1, y: 2 })).toBeCloseTo(0);
  });

  it("returns 5 for a 3-4-5 right triangle", () => {
    expect(distance({ x: 0, y: 0 }, { x: 3, y: 4 })).toBeCloseTo(5);
  });

  it("is symmetric", () => {
    const p = { x: 1, y: 2 };
    const q = { x: 4, y: 6 };
    expect(distance(p, q)).toBeCloseTo(distance(q, p));
  });
});

describe("translate", () => {
  it("shifts the point by the given deltas", () => {
    // Arrange
    const origin = { x: 1, y: 2 };
    // Act
    const moved = translate(origin, 3, -1);
    // Assert
    expect(moved).toEqual({ x: 4, y: 1 });
  });

  it("does not mutate the source point", () => {
    const p = { x: 1, y: 2 };
    translate(p, 99, 99);
    expect(p).toEqual({ x: 1, y: 2 });
  });
});
