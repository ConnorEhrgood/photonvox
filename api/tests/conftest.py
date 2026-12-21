"""Every test: no real Telnyx. The one network function of app/carrier/telnyx.py is replaced with one that fails, so a test that makes a client and forgets to
give it the fake (tests/fake_telnyx.py) fails here instead of reaching api.telnyx.com with whatever key it had."""
import pytest

from app.carrier import telnyx


@pytest.fixture(autouse=True)
def no_real_telnyx(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("a test reached the real Telnyx network function; give the client tests/fake_telnyx.py's transport")
    monkeypatch.setattr(telnyx, "httpx_transport", refuse)


@pytest.fixture(autouse=True)
def fresh_sweep_state():
    """The sweep remembers a pause and a probe between passes (module state, like the worker's process): each test starts without them."""
    from app.carrier import sweep
    sweep.reset()
    yield
    sweep.reset()
