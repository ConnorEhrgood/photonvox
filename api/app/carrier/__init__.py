"""Carriers with an API (Telnyx: docs/TELNYX.md): the adapter (`telnyx`), the 911 address helpers (`e911`), what a phone system must prove before it
may publish a carrier's routes (`gate`), the orchestration the routes and manage use (`service`) and the worker's sweep (`sweep`)."""

# The carriers PhotonVox orders and registers through an API. A number held through one of these is never part of the email-and-confirm way (Hickory's
# and any other carrier's, which is the default path): see app/emergency.py, app/compiler/compile.py.
PROVIDER_CARRIERS = frozenset({"telnyx"})
