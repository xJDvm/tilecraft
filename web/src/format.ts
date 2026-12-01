/** Human-readable labels for the stats panel and the tile grid. */

const KIB = 1024;
const MIB = 1024 * KIB;

/**
 * Formats a byte count as `B`, `KiB` or `MiB`.
 *
 * @throws {RangeError} if `bytes` is negative or not finite.
 */
export function formatBytes(bytes: number): string {
  if (!(bytes >= 0 && Number.isFinite(bytes))) {
    throw new RangeError(`byte count must be finite and non-negative, got ${bytes}`);
  }
  if (bytes < KIB) {
    return `${Math.round(bytes)} B`;
  }
  if (bytes < MIB) {
    return `${(bytes / KIB).toFixed(1)} KiB`;
  }
  return `${(bytes / MIB).toFixed(2)} MiB`;
}

/**
 * Formats a duration in milliseconds with two decimals.
 *
 * @throws {RangeError} if `ms` is negative or not finite.
 */
export function formatMs(ms: number): string {
  if (!(ms >= 0 && Number.isFinite(ms))) {
    throw new RangeError(`duration must be finite and non-negative, got ${ms}`);
  }
  return `${ms.toFixed(2)} ms`;
}
