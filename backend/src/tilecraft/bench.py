"""Benchmark tile rendering on the synthetic sample: ``python -m tilecraft.bench``.

Every tile from zoom 0 up to ``--max-zoom`` is rendered once per repeat. Each
repeat builds a fresh :class:`~tilecraft.tiler.Tiler`, so no rendering state
carries over between passes and every pass starts with a cold cache. The report
gives the number of tiles, the median and 95th percentile wall-clock time per
tile in milliseconds across all repeats, and the total encoded size of one pass.
Timings depend on the machine running the benchmark.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from tilecraft.geojson import load_geojson
from tilecraft.sample import generate_sample
from tilecraft.tiler import Tiler
from tilecraft.tiles import MAX_ZOOM, TileId

DEFAULT_SEED = 42
"""Seed of the synthetic sample when ``--seed`` is not given."""

DEFAULT_MAX_ZOOM = 6
"""Highest zoom level rendered when ``--max-zoom`` is not given."""

DEFAULT_REPEAT = 3
"""Number of passes over all tiles when ``--repeat`` is not given."""

MAX_REPEAT = 1000
"""Largest accepted value for ``--repeat``."""

PERCENTILE = 0.95
"""Fraction of tile renders that take at most the reported p95 time."""


@dataclass(frozen=True, slots=True)
class BenchResult:
    """Summary of one benchmark run.

    Attributes:
        tiles: Number of tiles rendered in one pass.
        median_ms: Median render time per tile over all passes, in milliseconds.
        p95_ms: 95th percentile render time per tile over all passes, in milliseconds.
        total_bytes: Sum of the encoded sizes of all tiles in one pass.
    """

    tiles: int
    median_ms: float
    p95_ms: float
    total_bytes: int


def _bounded_int(low: int, high: int) -> Callable[[str], int]:
    """Return an argparse type that accepts integers in ``[low, high]`` only."""

    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from exc
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be within [{low}, {high}], got {value}")
        return value

    return parse


def _all_tiles(max_zoom: int) -> list[TileId]:
    """Return every tile from zoom 0 to ``max_zoom`` inclusive, zoom by zoom."""
    return [
        TileId(z, x, y) for z in range(max_zoom + 1) for x in range(1 << z) for y in range(1 << z)
    ]


def _percentile(sorted_values: Sequence[float], fraction: float) -> float:
    """Return the nearest-rank percentile of a non-empty ascending sequence.

    Raises:
        ValueError: If ``sorted_values`` is empty or ``fraction`` is not in ``(0, 1]``.
    """
    if not sorted_values:
        raise ValueError("percentile of an empty sequence")
    if not 0.0 < fraction <= 1.0:
        raise ValueError(f"fraction must be within (0, 1], got {fraction!r}")
    return sorted_values[math.ceil(fraction * len(sorted_values)) - 1]


def run_benchmark(seed: int, max_zoom: int, repeat: int) -> BenchResult:
    """Render every tile up to ``max_zoom`` of the sample ``seed``, ``repeat`` times.

    Args:
        seed: Seed of the synthetic sample.
        max_zoom: Highest zoom level to render, from 0 to ``MAX_ZOOM``.
        repeat: Number of passes; each pass uses a fresh tiler.

    Returns:
        The tile count, the per-tile timing summary and the encoded size of a pass.
    """
    document = json.dumps(generate_sample(seed), separators=(",", ":")).encode("utf-8")
    dataset = load_geojson(document)
    tiles = _all_tiles(max_zoom)
    samples: list[float] = []
    total_bytes = 0
    for _ in range(repeat):
        tiler = Tiler(dataset)
        pass_bytes = 0
        for tile in tiles:
            started = time.perf_counter()
            result = tiler.render(tile)
            samples.append((time.perf_counter() - started) * 1000.0)
            pass_bytes += len(result.data)
        total_bytes = pass_bytes
    samples.sort()
    return BenchResult(
        tiles=len(tiles),
        median_ms=statistics.median(samples),
        p95_ms=_percentile(samples, PERCENTILE),
        total_bytes=total_bytes,
    )


def format_report(result: BenchResult) -> str:
    """Return the human-readable report for ``result``, one labelled value per line."""
    return "\n".join(
        [
            f"tiles: {result.tiles}",
            f"median ms/tile: {result.median_ms:.3f}",
            f"p95 ms/tile: {result.p95_ms:.3f}",
            f"total bytes: {result.total_bytes}",
        ]
    )


def main(argv: Sequence[str] | None = None) -> None:
    """Parse the command line, run the benchmark and print its report.

    Args:
        argv: Arguments without the program name; ``sys.argv[1:]`` when ``None``.
    """
    parser = argparse.ArgumentParser(
        prog="python -m tilecraft.bench",
        description="Render every tile of the synthetic sample with a cold cache.",
    )
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="seed of the synthetic sample"
    )
    parser.add_argument(
        "--max-zoom",
        type=_bounded_int(0, MAX_ZOOM),
        default=DEFAULT_MAX_ZOOM,
        help=f"highest zoom level rendered, from 0 to {MAX_ZOOM}",
    )
    parser.add_argument(
        "--repeat",
        type=_bounded_int(1, MAX_REPEAT),
        default=DEFAULT_REPEAT,
        help=f"number of passes over all tiles, from 1 to {MAX_REPEAT}",
    )
    args = parser.parse_args(argv)
    result = run_benchmark(args.seed, args.max_zoom, args.repeat)
    print(format_report(result))


if __name__ == "__main__":
    main()
