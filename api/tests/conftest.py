"""Every test: no real Telnyx. The one network function of app/carrier/telnyx.py is replaced with one that fails, so a test that makes a client and forgets to
give it the fake (tests/fake_telnyx.py) fails here instead of reaching api.telnyx.com with whatever key it had."""
import pytest

from app.carrier import telnyx
from app.phones import yealink as yealink_steps
from app.yealink import deliver, rps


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


@pytest.fixture(autouse=True)
def no_real_yealink(monkeypatch):
    """The same for Yealink's redirect service (app/yealink/rps.py): a test gives a client tests/fake_yealink.py's transport."""
    def refuse(*_a, **_k):
        raise AssertionError("a test reached the real Yealink network function; give the client tests/fake_yealink.py's transport")
    monkeypatch.setattr(rps, "httpx_transport", refuse)
    yealink_steps._silent["until"] = 0.0            # (module state, like the worker's process: each test starts without it)
    deliver.guesses.hits.clear()
