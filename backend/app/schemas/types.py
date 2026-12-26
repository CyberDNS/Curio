"""Types shared by the API schemas."""

from datetime import datetime
from typing import Annotated

from pydantic import WrapSerializer

from app.core.clock import as_utc

# The columns hold UTC without a timezone; the API says so with "Z", so that
# clients do not read the time as their own local time.
UTCDateTime = Annotated[
    datetime, WrapSerializer(lambda value, handler: handler(as_utc(value)))
]
