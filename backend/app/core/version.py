"""The version of this Curio build.

Images get it as the build argument CURIO_VERSION (a release such as 1.10.0, or a
dev version such as 1.10.1-dev.20261226153012). A local run without it reads the
repository's VERSION file and marks it as local.
"""

import os
from functools import cache
from pathlib import Path

ENV_VAR = "CURIO_VERSION"
VERSION_FILE = Path(__file__).resolve().parents[3] / "VERSION"
LOCAL = "local"


def read_version(environ=os.environ, version_file: Path = VERSION_FILE) -> str:
    """The build version, else VERSION with "+local", else "local"."""
    built = environ.get(ENV_VAR, "").strip()
    if built:
        return built
    try:
        base = version_file.read_text().strip()
    except OSError:
        base = ""
    return f"{base}+{LOCAL}" if base else LOCAL


@cache
def get_version() -> str:
    return read_version()
