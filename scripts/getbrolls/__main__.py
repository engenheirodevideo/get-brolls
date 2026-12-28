"""`python -m getbrolls`: the same entry point as the `getbrolls` command."""

from getbrolls.cli import entrypoint

if __name__ == "__main__":
    raise SystemExit(entrypoint())
