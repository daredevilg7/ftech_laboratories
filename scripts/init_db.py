"""Idempotent version-1 schema initialization for the selected service."""
import argparse
import importlib


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=("accounts", "ledger", "transfers"))
    args = parser.parse_args()
    app = importlib.import_module(f"services.{args.service}.app").create_app()
    print(f"{args.service}: schema initialized")
    app.extensions["gateway"].client.close()
    app.extensions["engine"].dispose()


if __name__ == "__main__":
    main()
