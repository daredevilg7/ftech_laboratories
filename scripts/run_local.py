"""Local fallback without Docker; uses Gunicorn and the same factories."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    root = Path(__file__).resolve().parents[1]
    children = []
    stop = False

    def shutdown(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    try:
        for service, port in (("accounts", 8001), ("ledger", 8002), ("transfers", 8003), ("web", 8080)):
            env = {**os.environ, "DATABASE_URL": f"sqlite:///{root}/data-local/{service}.db",
                   "ENABLE_DEMO_SEED": "true", "ACCOUNTS_SERVICE_URL": "http://127.0.0.1:8001",
                   "LEDGER_SERVICE_URL": "http://127.0.0.1:8002",
                   "TRANSFERS_SERVICE_URL": "http://127.0.0.1:8003"}
            children.append(subprocess.Popen([sys.executable, "-m", "gunicorn", "--bind", f"127.0.0.1:{port}",
                "--workers", "1", "--threads", "4", f"services.{service}.app:create_app()"], cwd=root, env=env))
        print("Web UI: http://127.0.0.1:8080 / APIs: 8001, 8002, 8003. Ctrl+C to stop.", flush=True)
        while not stop and all(child.poll() is None for child in children):
            time.sleep(0.2)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
