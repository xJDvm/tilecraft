"""Tests for the benchmark CLI.

Assertions avoid timing values: they check the tile count, the report labels and
the deterministic encoded size, which depend only on the sample and the tiler.
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tilecraft.bench import _percentile, main, run_benchmark

TILES_UP_TO_ZOOM_2 = 1 + 4 + 16
"""Tiles from zoom 0 to zoom 2 inclusive: one plus four plus sixteen."""


def test_cli_report_contains_tile_count_and_labels(capsys: pytest.CaptureFixture[str]) -> None:
    main(["--max-zoom", "2", "--repeat", "1"])
    out = capsys.readouterr().out
    assert f"tiles: {TILES_UP_TO_ZOOM_2}" in out
    for label in ("median ms/tile:", "p95 ms/tile:", "total bytes:"):
        assert label in out


def test_run_benchmark_counts_every_tile_per_zoom() -> None:
    assert run_benchmark(42, 0, 1).tiles == 1
    assert run_benchmark(42, 2, 1).tiles == TILES_UP_TO_ZOOM_2


def test_run_benchmark_reports_non_empty_output() -> None:
    result = run_benchmark(42, 2, 1)
    assert result.total_bytes > 0
    assert math.isfinite(result.median_ms)
    assert math.isfinite(result.p95_ms)


def test_total_bytes_do_not_depend_on_repeat() -> None:
    assert run_benchmark(42, 1, 1).total_bytes == run_benchmark(42, 1, 2).total_bytes


@pytest.mark.parametrize(
    "argv",
    [
        ["--max-zoom", "15"],
        ["--max-zoom", "-1"],
        ["--max-zoom", "two"],
        ["--repeat", "0"],
        ["--repeat", "1001"],
    ],
)
def test_cli_rejects_out_of_range_arguments(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(argv)
    assert excinfo.value.code == 2
    assert "error" in capsys.readouterr().err


@given(
    values=st.lists(st.floats(allow_nan=False, allow_infinity=False), min_size=1),
    fraction=st.floats(min_value=0.0, max_value=1.0, exclude_min=True),
)
def test_percentile_is_nearest_rank(values: list[float], fraction: float) -> None:
    ordered = sorted(values)
    p = _percentile(ordered, fraction)
    assert p in ordered
    assert sum(1 for v in ordered if v <= p) >= fraction * len(ordered)
    assert sum(1 for v in ordered if v < p) < fraction * len(ordered)


def test_percentile_rejects_empty_input_and_bad_fraction() -> None:
    with pytest.raises(ValueError):
        _percentile([], 0.5)
    with pytest.raises(ValueError):
        _percentile([1.0], 0.0)
    with pytest.raises(ValueError):
        _percentile([1.0], 1.5)
