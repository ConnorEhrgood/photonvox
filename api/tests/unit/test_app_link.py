"""The link the PhotonVox app opens (app/routes/devices.py app_link; docs/A3-ANDROID.md "The pairing link"): its four keys, exactly, every value
percent-encoded so that it reads back the same through a standard query parser, and the pin only for a gateway GATEWAY_PINS lists."""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from app.config import settings
from app.routes import devices as routes

PIN = "n4bQgYhMfWWaL+qgxVrQFaO/TxsrC4Is0V1sFbDwCgg="           # has a "+" and a "/": the characters a query parser must not damage
URL = "wss://10.10.0.60:8443/v1/device"


def read(link: str):
    u = urlsplit(link)
    return u.scheme, u.netloc, u.path, parse_qs(u.query, keep_blank_values=True, strict_parsing=True)


def test_the_link_names_the_code_the_api_and_the_gateway_and_no_pin_unless_one_is_listed(monkeypatch):
    monkeypatch.setattr(settings, "gateway_pins", "")
    link = routes.app_link("K7MPQ2XR", "https://api.vox.photonind.com", URL)
    assert link == "photonvox://pair?c=K7MPQ2XR&a=https%3A%2F%2Fapi.vox.photonind.com&g=wss%3A%2F%2F10.10.0.60%3A8443%2Fv1%2Fdevice"
    assert read(link) == ("photonvox", "pair", "", {"c": ["K7MPQ2XR"], "a": ["https://api.vox.photonind.com"], "g": [URL]})


def test_a_listed_gateway_adds_its_pins_with_the_plus_and_slash_encoded(monkeypatch):
    other = "47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU="
    monkeypatch.setattr(settings, "gateway_pins", f"wss://10.10.0.60:8443={PIN},{other} wss://elsewhere.example={other}")
    link = routes.app_link("K7MPQ2XR", "http://192.168.1.20:8113", URL)
    assert "+" not in link and link.count("&") == 3 and "%2B" in link
    *_, q = read(link)
    assert list(q) == ["c", "a", "g", "p"] and q["p"] == [f"{PIN},{other}"] and q["a"] == ["http://192.168.1.20:8113"]
    assert "p=" not in routes.app_link("K7MPQ2XR", "https://api.example", "wss://unlisted.example/v1/device")      # another gateway: no pin
    assert "p=" not in routes.app_link("K7MPQ2XR", "https://api.example", "")                                       # no gateway URL at all


def test_the_api_origin_is_the_setting_else_the_request(monkeypatch):
    class Req:
        base_url = "https://api.seen-by-the-proxy.example/"
    monkeypatch.setattr(settings, "api_url", "")
    assert routes._api_origin(Req()) == "https://api.seen-by-the-proxy.example"
    monkeypatch.setattr(settings, "api_url", " http://192.168.1.20:8113/ ")
    assert routes._api_origin(Req()) == "http://192.168.1.20:8113"
