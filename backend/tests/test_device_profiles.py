"""Device profiles are browser emulation: the same engine at another screen. A page that is too wide for a phone must be
reported for the phone and not for a tablet or a desktop. The shop fixture carries a fixed-width layout on request; the
agent is never told. Mock model, loopback fixture."""

from backend.functional_testing import devices

from .test_environment_runs import session
from .test_functional_testing import browser


def layout(view):
    return [d for d in view["exploration"]["defects"] if d["rule"] == "layout"]


def test_the_profiles_are_labelled_as_emulation():
    assert set(devices.PROFILES) == {"desktop", "android", "iphone", "tablet"}
    assert "not native" in devices.NOTE
    assert devices.PROFILES["android"]["viewport"][0] < devices.PROFILES["tablet"]["viewport"][0] < devices.PROFILES["desktop"]["viewport"][0]


@browser
def test_a_fixed_width_page_fails_on_a_phone_only(provider_server, monkeypatch):
    # The same application, three screens. Only the narrow one has to scroll sideways.
    _, phone = session(provider_server, "shop", ("wide_layout",), monkeypatch, device="android")
    _, tablet = session(provider_server, "shop", ("wide_layout",), monkeypatch, device="tablet")
    _, desktop = session(provider_server, "shop", ("wide_layout",), monkeypatch, device="desktop")
    assert phone["exploration"]["device"] == "android" and tablet["exploration"]["device"] == "tablet"
    found = layout(phone)
    assert found and "412px" in found[0]["actual"], found
    assert layout(tablet) == [] and layout(desktop) == []


@browser
def test_a_responsive_application_is_clean_on_every_phone(provider_server, monkeypatch):
    healthy, view = session(provider_server, "shop", (), monkeypatch, device="iphone")
    assert healthy["false_positives"] == [] and layout(view) == [], healthy
    assert view["exploration"]["device"] == "iphone"
