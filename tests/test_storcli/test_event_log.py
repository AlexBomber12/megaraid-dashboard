from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from megaraid_dashboard.storcli.event_log import parse_event_log, read_event_log
from megaraid_dashboard.storcli.exceptions import StorcliError

SAMPLE = """seqNum: 0x00000019
Time: Mon Jun 27 01:49:45 2022

Code: 0x0000010b
Class: 1
Locale: 0x02
Event Description: Command timeout on PD 10(e0x08/s5) Path 500304801831d4c5, CDB: 88 00
Event Data:
===========
Device ID: 16
Enclosure Index: 8
Slot Number: 5
Time: ignored
Code: ignored
Class: 4
Locale: 0x80

seqNum: 0x00000018
Seconds since last reboot: 15
Event Description: Device inserted
Event Data:
===========
None

Controller = 0
Status = Success
Description = None
Events = GETEVENTS
Controller Properties :
=======================
"""


@pytest.mark.parametrize(
    ("event_class", "locale"), zip(range(-2, 6), [1, 2, 4, 8, 16, 32, 64, 128], strict=True)
)
def test_header_metadata(event_class: int, locale: int) -> None:
    event, missing = parse_event_log(
        SAMPLE.replace("Class: 1", f"Class: {event_class}").replace(
            "Locale: 0x02", f"Locale: {locale:#x}"
        )
    )
    assert (event.event_class, event.locale, event.code, event.time) == (
        event_class,
        locale,
        "0x0000010b",
        "Mon Jun 27 01:49:45 2022",
    )
    assert missing.event_class is missing.locale is None
    invalid = parse_event_log(
        SAMPLE.replace("Class: 1", "Class: N/A").replace("Locale: 0x02", "Locale: xx")
    )[0]
    assert invalid.event_class is invalid.locale is None


@pytest.mark.parametrize("sudo", [False, True])
def test_read_fixed_log_command(sudo: bool) -> None:
    with patch(
        "subprocess.run", return_value=subprocess.CompletedProcess([], 0, SAMPLE.encode())
    ) as run:
        events = read_event_log("/opt/storcli", use_sudo=sudo)
    argv = ["/opt/storcli", "/c0", "show", "events", "type=latest=1000"]
    run.assert_called_once_with(
        ["sudo", "-n", "--", *argv] if sudo else argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=15,
        check=True,
    )
    assert [event.sequence for event in events] == ["0x00000019", "0x00000018"]
    assert events[0].description.startswith("Command timeout on PD")
    assert events[1].code == ""
    assert events[1].time == "15 s after controller reboot"


@pytest.mark.parametrize(
    "output",
    [
        "Status = Failure",
        "Status = Success",
        SAMPLE.replace("seqNum: 0x00000019", "seqNum:"),
        SAMPLE.replace("Status = Success", ""),
        "Status = Failure\nStatus = Success",
    ],
)
def test_unavailable_output_is_not_empty(output: str) -> None:
    with pytest.raises(StorcliError):
        parse_event_log(output)


def test_confirmed_empty_log() -> None:
    assert parse_event_log("No events found.\nStatus = Success") == []


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError(),
        subprocess.CalledProcessError(1, "storcli"),
        subprocess.TimeoutExpired("storcli", 15),
    ],
)
def test_unavailable_read(error: Exception) -> None:
    with patch("subprocess.run", side_effect=error), pytest.raises(StorcliError):
        read_event_log("/opt/storcli", use_sudo=False)
