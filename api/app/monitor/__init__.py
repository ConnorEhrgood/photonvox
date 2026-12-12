"""Monitoring (docs/STEP5-PLAN.md): the pure core (rules, classify, useragent) that turns engine readings into states and problems; store,
which turns what the rules keep between cycles into migration 0015's rows and back; the collector, the `monitor` service that reads the
engines and writes the snapshots (`python -m app.monitor`), with its usage figures (usage) and phone providers (providers); and the worker's
watchdog over it (watchdog)."""
