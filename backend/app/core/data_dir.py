"""Whether the data folder survives an update of the container.

In the container the database lives in /app/data. Unless that folder is mapped
to a volume or a folder of the server, it belongs to the container and is gone
with the next update.
"""

import os
from functools import cache
from pathlib import Path

from app.core.config import settings

CONTAINER_DATA_DIR = Path("/app/data")
MOUNTINFO = Path("/proc/self/mountinfo")

UNMAPPED_WARNING = (
    "The data folder /app/data is not mapped to a volume or a folder of the "
    "server. Curio's database is inside the container and will be lost with the "
    "next update. Map /app/data to a folder on a local disk (not a network share)."
)


def _mount_points(mountinfo: Path = MOUNTINFO) -> set[str]:
    try:
        lines = mountinfo.read_text().splitlines()
    except OSError:
        return set()
    # The fifth field is the mount point, with spaces written as \040
    return {
        fields[4].replace("\\040", " ")
        for fields in (line.split() for line in lines)
        if len(fields) > 4
    }


def is_mapped(path: Path, mountinfo: Path = MOUNTINFO) -> bool:
    """True when the folder is a mount point of its own."""
    return os.path.ismount(path) or str(path) in _mount_points(mountinfo)


def data_dir_unmapped() -> bool:
    """True when the data folder is the container's own folder and not mapped.

    Only the container's /app/data is checked; a data folder elsewhere (a
    development setup) is the operator's choice.
    """
    return _data_dir_unmapped(str(Path(settings.DATA_DIR).resolve()))


@cache
def _data_dir_unmapped(data_dir: str) -> bool:
    path = Path(data_dir)
    if path != CONTAINER_DATA_DIR:
        return False
    return not is_mapped(path)
