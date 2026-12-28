"""Entrypoint for the optional packaged service, without the Qt UI."""

from skill_manager.team.server import main

if __name__ == "__main__":
    raise SystemExit(main())
