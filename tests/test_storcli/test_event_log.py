from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from megaraid_dashboard.storcli.event_log import parse_event_log, read_event_log
from megaraid_dashboard.storcli.exceptions import StorcliError

SAMPLE = """Controller = 0
seqNum: 0x00000019
Time: Sun Dec 6 09:10:11 2026
Code: 0x72
Event Description: Device changed: online
Event Data:
Device ID: 16
seqNum: 0x00000018
Seconds since last reboot: 15
Event Description: Device inserted
Status = Success
"""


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
    assert events[0].description == "Device changed: online"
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
