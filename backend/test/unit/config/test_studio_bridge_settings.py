import pytest

from yuxi.infrastructure.runtime_settings import get_studio_bridge_settings

pytestmark = pytest.mark.unit

KEY = "k" * 32
NAMES = (
    "YUXI_STUDIO_TENANT_ID",
    "YUXI_STUDIO_SIGNING_KEY",
    "YUXI_YUDAO_AUTHZ_URL",
    "YUXI_YUDAO_AUTHZ_KEY",
    "YUXI_YUDAO_AUTHZ_CACHE_SECONDS",
    "YUXI_STUDIO_METERING_KEY",
    "YUXI_YUDAO_APP_TENANTS",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("YUXI_INSTANCE_ID", "plane-a")


def test_unset_bridge_is_disabled():
    assert get_studio_bridge_settings() is None


@pytest.mark.parametrize(
    "env",
    [
        {"YUXI_STUDIO_TENANT_ID": "21"},
        {"YUXI_STUDIO_TENANT_ID": "21", "YUXI_STUDIO_SIGNING_KEY": "short"},
        {"YUXI_STUDIO_TENANT_ID": "abc", "YUXI_STUDIO_SIGNING_KEY": KEY},
        {"YUXI_STUDIO_TENANT_ID": "21", "YUXI_STUDIO_SIGNING_KEY": KEY, "YUXI_YUDAO_AUTHZ_URL": "ftp://java"},
        {
            "YUXI_STUDIO_TENANT_ID": "21",
            "YUXI_STUDIO_SIGNING_KEY": KEY,
            "YUXI_YUDAO_AUTHZ_URL": "https://java/a",
            "YUXI_YUDAO_AUTHZ_KEY": "x",
        },
        {"YUXI_YUDAO_AUTHZ_KEY": KEY},
        {"YUXI_STUDIO_METERING_KEY": KEY},
    ],
)
def test_partial_or_weak_bridge_config_fails_fast(monkeypatch, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        get_studio_bridge_settings()


def test_missing_instance_fails_fast(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    monkeypatch.setenv("YUXI_INSTANCE_ID", "")
    with pytest.raises(ValueError):
        get_studio_bridge_settings()


def test_complete_managed_bridge(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    monkeypatch.setenv("YUXI_YUDAO_AUTHZ_URL", "https://java.internal/authz")
    monkeypatch.setenv("YUXI_YUDAO_AUTHZ_KEY", "a" * 32)
    monkeypatch.setenv("YUXI_YUDAO_AUTHZ_CACHE_SECONDS", "0")
    settings = get_studio_bridge_settings()
    assert settings.managed_execution and settings.authz_cache_seconds == 0 and settings.instance_id == "plane-a"


def test_delegation_without_authz_is_not_managed(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    settings = get_studio_bridge_settings()
    assert settings is not None and not settings.managed_execution and settings.authz_cache_seconds == 30


@pytest.mark.parametrize("metering", ["short", KEY])
def test_metering_key_must_be_strong_and_distinct(monkeypatch, metering):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    monkeypatch.setenv("YUXI_STUDIO_METERING_KEY", metering)
    with pytest.raises(ValueError):
        get_studio_bridge_settings()


def test_metering_key_falls_back_to_signing_key(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    assert get_studio_bridge_settings().meter_key == KEY
    monkeypatch.setenv("YUXI_STUDIO_METERING_KEY", "m" * 32)
    assert get_studio_bridge_settings().meter_key == "m" * 32


def test_app_tenants_bind_apps_to_studio_tenant(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    monkeypatch.setenv("YUXI_YUDAO_APP_TENANTS", "team-a=21, review.app:1=21")
    settings = get_studio_bridge_settings()
    assert settings.app_ids == ("team-a", "review.app:1")
    assert settings.tenant_id == "21"
    assert get_studio_bridge_settings().meter_key == KEY


@pytest.mark.parametrize(
    "raw",
    [
        ",",
        "team-a=21,",
        "team-a",
        "team-a=22",
        "team-a=abc",
        "=21",
        "-bad=21",
        "team-a=21,team-a=21",
        "studio=21",
        "creation=21",
        "assistant=21",
    ],
)
def test_invalid_app_tenant_bindings_fail_fast(monkeypatch, raw):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    monkeypatch.setenv("YUXI_YUDAO_APP_TENANTS", raw)
    with pytest.raises(ValueError):
        get_studio_bridge_settings()


def test_blank_app_tenant_binding_is_treated_as_unset(monkeypatch):
    monkeypatch.setenv("YUXI_STUDIO_TENANT_ID", "21")
    monkeypatch.setenv("YUXI_STUDIO_SIGNING_KEY", KEY)
    monkeypatch.setenv("YUXI_YUDAO_APP_TENANTS", "  ")
    assert get_studio_bridge_settings().app_ids == ()
