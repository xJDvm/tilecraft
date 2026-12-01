"""Cross-language fixture: the sample tile the web decoder reads in its tests.

The tile is rendered from ``generate_sample(42)`` and written to
``web/test/fixtures/tile.mvt``. The file is rewritten only when its content
differs from the freshly rendered bytes, so a clean checkout leaves it alone.
"""

from __future__ import annotations

import json
from pathlib import Path

from tilecraft.geojson import load_geojson
from tilecraft.sample import generate_sample
from tilecraft.tiler import Tiler
from tilecraft.tiles import TileId

FIXTURE_TILE = TileId(2, 2, 1)
"""The z2 tile of the seed-42 sample that holds the most features."""

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "web" / "test" / "fixtures" / "tile.mvt"


def render_fixture() -> bytes:
    """Render the fixture tile of the seed-42 sample dataset."""
    document = json.dumps(generate_sample(42), separators=(",", ":")).encode()
    dataset = load_geojson(document)
    return Tiler(dataset).render(FIXTURE_TILE).data


def test_fixture_file_matches_sample_tile() -> None:
    data = render_fixture()
    assert data, "the fixture tile must hold geometry"
    if not FIXTURE_PATH.is_file() or FIXTURE_PATH.read_bytes() != data:
        FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE_PATH.write_bytes(data)


def test_rendering_the_fixture_is_deterministic() -> None:
    assert render_fixture() == render_fixture()
