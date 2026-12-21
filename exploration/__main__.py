"""Run a local demonstration. Profiles are fixtures, not a login mechanism."""
import argparse
import json

from .application import reopen
from .example import GUIDE_ONLY, PLATFORM, SUPPORT, provider


class Failing:
    def open(self, request):
        raise OSError("Simulated outage")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("example", nargs="?", default="plataforma",
                        choices=("plataforma", "soporte", "guia", "fallo"))
    example = parser.parse_args().example
    request = {"soporte": SUPPORT, "guia": GUIDE_ONLY}.get(example, PLATFORM)
    result = reopen(request, Failing() if example == "fallo" else provider())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result["estado"] == "no_disponible" else 0


if __name__ == "__main__":
    raise SystemExit(main())
