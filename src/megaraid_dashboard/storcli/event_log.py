"""Read the controller's text-only event log using one fixed StorCLI invocation."""

from __future__ import annotations

import re
import subprocess

from pydantic import BaseModel

from megaraid_dashboard.storcli.exceptions import StorcliError

EVENT_LOG_ARGS = ("/c0", "show", "events", "type=latest=1000")


class ControllerEvent(BaseModel):
    sequence: str
    time: str
    description: str
    code: str
    event_class: int | None = None
    locale: int | None = None


def _integer(value: str, pattern: str, base: int) -> int | None:
    return int(value, base) if re.fullmatch(pattern, value) else None


def parse_event_log(output: str) -> list[ControllerEvent]:
    lines = [line.strip() for line in output.splitlines()]
    statuses = [
        line.partition("=")[2].strip().lower()
        for line in lines
        if re.match(r"^Status\s*=", line, re.I)
    ]
    if statuses != ["success"]:
        raise StorcliError("StorCLI did not confirm a successful controller log read.")
    records: list[dict[str, str]] = []
    header = False
    for line in lines:
        key, _, value = line.partition(":")
        if key == "seqNum":
            header = True
            records.append({"seqNum": value.strip()})
        elif key == "Event Data":
            header = False
        elif header and key == "Seconds since last reboot" and value.strip().isdigit():
            records[-1]["Time"] = f"{value.strip()} s after controller reboot"
        elif header and key in {"Time", "Code", "Class", "Locale", "Event Description"}:
            records[-1][key] = value.strip()
    if not records and not any(
        re.fullmatch(r"No events(?: found| available)?\.?", line, re.I) for line in lines
    ):
        raise StorcliError("StorCLI returned no recognizable event records.")
    events = []
    for record in records:
        if not all(record.get(key) for key in ("seqNum", "Time", "Event Description")):
            raise StorcliError("StorCLI returned an incomplete event record.")
        events.append(
            ControllerEvent(
                event_class=_integer(record.get("Class", ""), r"[+-]?[0-9]+", 10),
                locale=_integer(record.get("Locale", ""), r"0[xX][0-9a-fA-F]+", 16),
                sequence=record["seqNum"],
                time=record["Time"],
                description=record["Event Description"],
                code=record.get("Code", ""),
            )
        )
    return events


def read_event_log(binary_path: str, *, use_sudo: bool) -> list[ControllerEvent]:
    command = [binary_path, *EVENT_LOG_ARGS]
    if use_sudo:
        command = ["sudo", "-n", "--", *command]
    try:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=True
        )
    except subprocess.TimeoutExpired as exc:
        raise StorcliError("StorCLI timed out while reading the controller log.") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise StorcliError(
            "Check StorCLI support and service permission to read the event log."
        ) from exc
    return parse_event_log(result.stdout.decode(errors="replace"))
