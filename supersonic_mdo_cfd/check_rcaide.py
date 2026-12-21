"""Check the project-local RCAIDE installation."""

from importlib.metadata import version
from pathlib import Path
import json
import sys


def main():
    import RCAIDE

    vehicle = RCAIDE.Vehicle()
    result = {
        "python": sys.executable,
        "rcaide_version": version("RCAIDE-LEADS"),
        "rcaide_module": str(Path(RCAIDE.__file__).resolve()),
        "vehicle_type": type(vehicle).__name__,
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
