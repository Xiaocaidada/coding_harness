from src.config import app_mode, debug_enabled, parse_bool


def test_debug_enabled_when_env_set(monkeypatch):
    monkeypatch.setenv("APP_MODE", "debug")
    assert app_mode() == "debug"
    assert debug_enabled() is True
