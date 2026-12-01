/**
 * A number with its unit, such as `25 ms`. The unit has no space and does not start with a digit. Converts only
 * between units that are 1 base unit with an SI prefix (`ms` and `us`), and between `deg` and `rad`.
 */
export class Quantity {
  // A bare number has no unit: `12` and `3e2` are not values.
  static readonly #NUMBER = /[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/.source;
  static readonly #TEXT = new RegExp(
    String.raw`^(?!\s*${Quantity.#NUMBER}\s*$)\s*(${Quantity.#NUMBER})\s*([^\s\d.+-]\S*)\s*$`
  );
  static readonly #PREFIXES: Record<string, number> = { n: 1e-9, u: 1e-6, µ: 1e-6, m: 1e-3, k: 1e3, M: 1e6 };
  static readonly #BASES: Record<string, { base: string; factor: number }> = {
    deg: { base: 'rad', factor: Math.PI / 180 }
  };

  readonly number: number;
  readonly unit: string;

  constructor(number: number, unit: string) {
    this.number = number;
    this.unit = unit;
  }

  static parse(text: string): Quantity | undefined {
    const match = Quantity.#TEXT.exec(text);
    return match ? new Quantity(Number(match[1]), match[2]) : undefined;
  }

  /** Rounded to 12 significant digits, so 3 steps of 0.1 give `0.3`. */
  static tidy(number: number): number {
    return Number(number.toPrecision(12));
  }

  /** Undefined when the 2 units do not convert. */
  in(unit: string): number | undefined {
    if (unit === this.unit) return this.number;
    const [from, to] = [Quantity.#scale(this.unit), Quantity.#scale(unit)];
    return from.base === to.base ? Quantity.tidy((this.number * from.factor) / to.factor) : undefined;
  }

  /** `number` in `unit`, written in this quantity's unit when the 2 convert, such as `250 us` for 0.25 ms. */
  restate(number: number, unit: string): string {
    const each = new Quantity(1, unit).in(this.unit);
    return each === undefined ? `${Quantity.tidy(number)} ${unit}` : `${Quantity.tidy(number * each)} ${this.unit}`;
  }

  toString(): string {
    return `${this.number} ${this.unit}`;
  }

  static #scale(unit: string): { base: string; factor: number } {
    const known = Quantity.#BASES[unit];
    if (known) return known;
    const factor = unit.length > 1 ? Quantity.#PREFIXES[unit[0]] : undefined;
    return factor === undefined ? { base: unit, factor: 1 } : { base: unit.slice(1), factor };
  }
}
