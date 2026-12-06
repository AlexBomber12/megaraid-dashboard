"""Compare firmware wall time with the collector host at the instant of the inventory read."""

from datetime import UTC, datetime


def clock_basis(wall: str, observed: datetime) -> str | None:
    try:
        clock = datetime.strptime(wall, "%m/%d/%Y, %H:%M:%S")
    except ValueError:
        return None
    for basis, candidate in (("utc", observed.astimezone(UTC)), ("local", observed.astimezone())):
        if abs((clock - candidate.replace(tzinfo=None)).total_seconds()) <= 60:
            return basis
    return None


def controller_event_time(value: str, basis: str | None) -> str | None:
    if basis is None:
        return None
    try:
        wall = datetime.strptime(value, "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    if basis == "utc":
        return wall.replace(tzinfo=UTC).isoformat()
    first = wall.astimezone(UTC)
    second = wall.replace(fold=1).astimezone(UTC)
    if first != second or first.astimezone().replace(tzinfo=None) != wall:
        return None
    return first.isoformat()
