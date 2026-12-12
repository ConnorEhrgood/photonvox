"""`python -m app.monitor`: the monitor service (app/monitor/collector.py; docker-compose.yml `monitor`)."""
from app.monitor.collector import main

if __name__ == "__main__":  # pragma: no cover
    main()
