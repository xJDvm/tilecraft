from pathlib import Path

import pytest

from tilecraft.config import DEFAULT_CORS, Settings

_VARIABLES = (
    "TILECRAFT_HOST",
    "TILECRAFT_PORT",
    "TILECRAFT_DATA",
    "TILECRAFT_CACHE_MB",
    "TILECRAFT_CORS",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_defaults_are_safe_and_serve_the_sample() -> None:
    settings = Settings.from_env()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8766
    assert settings.data is None
    assert settings.cache_bytes == 64 * 1024 * 1024
    assert settings.cors_origins == ("http://127.0.0.1:5173",)
    assert settings.cors_origins == DEFAULT_CORS
    assert settings.render_concurrency == 4


def test_overrides_are_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TILECRAFT_HOST", "0.0.0.0")
    monkeypatch.setenv("TILECRAFT_PORT", "9000")
    monkeypatch.setenv("TILECRAFT_DATA", "/data/towns.geojson")
    monkeypatch.setenv("TILECRAFT_CACHE_MB", "8")
    monkeypatch.setenv("TILECRAFT_CORS", "https://a.example, https://b.example")
    settings = Settings.from_env()
    assert settings.host == "0.0.0.0"
    assert settings.port == 9000
    assert settings.data == Path("/data/towns.geojson")
    assert settings.cache_bytes == 8 * 1024 * 1024
    assert settings.cors_origins == ("https://a.example", "https://b.example")


def test_blank_variables_fall_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TILECRAFT_HOST", "  ")
    monkeypatch.setenv("TILECRAFT_PORT", "")
    monkeypatch.setenv("TILECRAFT_DATA", "")
    monkeypatch.setenv("TILECRAFT_CACHE_MB", " ")
    monkeypatch.setenv("TILECRAFT_CORS", " , ")
    assert Settings.from_env() == Settings()


def test_cache_of_zero_megabytes_disables_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TILECRAFT_CACHE_MB", "0")
    assert Settings.from_env().cache_bytes == 0


@pytest.mark.parametrize("raw", ["0", "65536", "-1", "eight", "8.5"])
def test_port_outside_range_or_not_integer_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("TILECRAFT_PORT", raw)
    with pytest.raises(ValueError, match="TILECRAFT_PORT"):
        Settings.from_env()


@pytest.mark.parametrize("raw", ["-1", "65537", "big"])
def test_cache_size_outside_range_or_not_integer_is_rejected(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("TILECRAFT_CACHE_MB", raw)
    with pytest.raises(ValueError, match="TILECRAFT_CACHE_MB"):
        Settings.from_env()


def test_port_bounds_are_inclusive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TILECRAFT_PORT", "1")
    assert Settings.from_env().port == 1
    monkeypatch.setenv("TILECRAFT_PORT", "65535")
    assert Settings.from_env().port == 65535
