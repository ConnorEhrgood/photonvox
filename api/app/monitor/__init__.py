"""Monitoring (docs/STEP5-PLAN.md): the pure core (rules, classify, useragent) that turns engine readings into states and problems, and
store, which turns what the rules keep between cycles into migration 0015's rows and back. The collector that reads the engines and writes
the snapshots (`python -m app.monitor`) comes in WP5."""
