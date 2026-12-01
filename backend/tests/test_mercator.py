import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.mercator import (
    MAX_LAT,
    R,
    lonlat_to_unit,
    lonlat_to_world,
    unit_to_lonlat,
    world_to_lonlat,
)

lons = st.floats(min_value=-180.0, max_value=180.0)
lats = st.floats(min_value=-MAX_LAT, max_value=MAX_LAT)
units = st.floats(min_value=0.0, max_value=1.0)


def test_origin_maps_to_center_of_unit_square() -> None:
    assert lonlat_to_unit(0.0, 0.0) == (0.5, 0.5)


def test_world_edges() -> None:
    x, _ = lonlat_to_world(180.0, 0.0)
    assert x == pytest.approx(math.pi * R)
    assert lonlat_to_unit(-180.0, MAX_LAT) == pytest.approx((0.0, 0.0))
    assert lonlat_to_unit(180.0, -MAX_LAT) == pytest.approx((1.0, 1.0))


def test_north_is_top_of_grid() -> None:
    _, v_north = lonlat_to_unit(0.0, 60.0)
    _, v_south = lonlat_to_unit(0.0, -60.0)
    assert v_north < 0.5 < v_south


def test_latitude_above_limit_is_clipped() -> None:
    assert lonlat_to_world(0.0, 89.0) == lonlat_to_world(0.0, MAX_LAT)
    assert lonlat_to_world(0.0, -89.0) == lonlat_to_world(0.0, -MAX_LAT)
    assert lonlat_to_unit(10.0, 89.0)[1] == pytest.approx(0.0)


@pytest.mark.parametrize(
    ("lon", "lat"),
    [
        (math.nan, 0.0),
        (0.0, math.nan),
        (math.inf, 0.0),
        (0.0, -math.inf),
        (180.5, 0.0),
        (-180.0001, 0.0),
    ],
)
def test_invalid_coordinates_raise(lon: float, lat: float) -> None:
    with pytest.raises(ValueError):
        lonlat_to_world(lon, lat)
    with pytest.raises(ValueError):
        lonlat_to_unit(lon, lat)


@settings(deadline=None)
@given(lon=lons, lat=lats)
def test_lonlat_round_trip(lon: float, lat: float) -> None:
    back_lon, back_lat = world_to_lonlat(*lonlat_to_world(lon, lat))
    assert abs(back_lon - lon) < 1e-9
    assert abs(back_lat - lat) < 1e-9


@settings(deadline=None)
@given(lon=lons, lat=lats)
def test_unit_round_trip(lon: float, lat: float) -> None:
    u, v = lonlat_to_unit(lon, lat)
    assert 0.0 <= u <= 1.0
    assert 0.0 <= v <= 1.0
    back_lon, back_lat = unit_to_lonlat(u, v)
    assert abs(back_lon - lon) < 1e-9
    assert abs(back_lat - lat) < 1e-9


@settings(deadline=None)
@given(u=units, v=units)
def test_unit_to_lonlat_stays_in_bounds(u: float, v: float) -> None:
    lon, lat = unit_to_lonlat(u, v)
    assert -180.0 - 1e-9 <= lon <= 180.0 + 1e-9
    assert -MAX_LAT - 1e-9 <= lat <= MAX_LAT + 1e-9
