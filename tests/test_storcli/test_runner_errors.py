from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from megaraid_dashboard.storcli import (
    StorcliCommandFailed,
    StorcliParseError,
    run_storcli,
    runner,
)


class _Process:
    def __init__(self, stdout: bytes, stderr: bytes, returncode: int) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode
        self.killed = False
        self.waited = False

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> None:
        self.waited = True


class _SlowProcess(_Process):
    async def communicate(self) -> tuple[bytes, bytes]:
        await asyncio.sleep(1)
        return b"", b""


@pytest.mark.asyncio
async def test_timeout_kills_process_and_raises_command_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _SlowProcess(b"", b"", 0)
    monkeypatch.setattr(runner, "_killpg", None)

    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> _SlowProcess:
        return process

    async def fake_wait_for(awaitable: Any, _timeout: float) -> Any:
        # Cancel the awaitable to clean up the running task before we raise.
        if hasattr(awaitable, "close"):
            awaitable.close()
        raise TimeoutError("timed out")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)
    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)

    with pytest.raises(StorcliCommandFailed, match="timed out"):
        await run_storcli(
            ["/c0", "show", "all"],
            use_sudo=False,
            binary_path="storcli64",
            timeout_seconds=0.01,
        )

    assert process.killed is True
    assert process.waited is True


@pytest.mark.asyncio
async def test_json_root_not_object_raises_parse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> _Process:
        return _Process(b"[1, 2, 3]", b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliParseError, match="JSON root is not an object"):
        await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")


@pytest.mark.asyncio
async def test_empty_stderr_returns_empty_tail(monkeypatch: pytest.MonkeyPatch) -> None:
    # When stderr is empty and the exit code is non-zero, _tail("") -> "" is exercised.
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> _Process:
        return _Process(b"", b"", 5)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed) as exc_info:
        await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")
    assert "exited with code 5" in str(exc_info.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("write", [False, True])
@pytest.mark.parametrize("already_exited", [False, True])
async def test_cancel_reaps_without_retry(
    monkeypatch: pytest.MonkeyPatch, already_exited: bool, write: bool
) -> None:
    started = asyncio.Event()
    launches = []

    class Child(_Process):
        async def communicate(self) -> tuple[bytes, bytes]:
            started.set()
            if not self.killed:
                await asyncio.sleep(10)
            return b"", b""

        def kill(self) -> None:
            super().kill()
            if already_exited:
                raise ProcessLookupError

    child = Child(b"", b"", 0)
    monkeypatch.setattr(runner, "_killpg", None)

    async def spawn(*args: str, **kwargs: Any) -> Child:
        launches.append(args)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    command = ["/c0/e252/s7", "stop", "locate"] if write else ["/c0", "show", "all"]
    task = asyncio.create_task(run_storcli(command, use_sudo=False, binary_path="storcli64"))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    if write:
        with pytest.raises(StorcliCommandFailed, match="outcome unknown") as failure:
            await task
        assert isinstance(failure.value.__cause__, asyncio.CancelledError)
    else:
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(launches) == 1
    assert child.killed and child.waited


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process groups and procfs")
@pytest.mark.parametrize("mode", ["wait", "exit", "cancel", "detached"])
async def test_inherited_pipe_does_not_delay_shutdown(tmp_path: Path, mode: str) -> None:
    executable = tmp_path / "fake"
    marker = tmp_path / "child"
    sleeper = "setsid sleep" if mode == "detached" else "sleep"
    executable.write_text(
        '#!/bin/sh\ncd "$(dirname "$0")" || exit 1\n'
        f'{sleeper} 7 &\necho "$!" > child\n' + ("exit 0\n" if mode == "exit" else "wait\n")
    )
    executable.chmod(0o700)
    descriptors = len(os.listdir("/proc/self/fd"))
    started = asyncio.get_running_loop().time()
    task = asyncio.create_task(
        run_storcli(
            ["/c0", "show", "all"],
            binary_path=str(executable),
            use_sudo=False,
            timeout_seconds=15 if mode == "cancel" else 1,
        )
    )
    if mode == "cancel":
        async with asyncio.timeout(3):
            while not marker.exists() or not marker.read_text().strip():
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(StorcliCommandFailed, match="timed out"):
            await task
    assert asyncio.get_running_loop().time() - started < 5
    stat = Path("/proc") / marker.read_text().strip() / "stat"
    if mode == "detached":
        # The independent session is still alive. Its open write ends must
        # not pin a pair of descriptors in the dashboard after each timeout.
        await asyncio.sleep(0.1)
        assert stat.read_text().split()[2] != "Z"
        assert len(os.listdir("/proc/self/fd")) == descriptors
        return
    with contextlib.suppress(FileNotFoundError):
        assert stat.read_text().split()[2] == "Z"


@pytest.mark.parametrize("cancel_read", [False, True])
async def test_signal_denied_and_open_pipe_preserve_failure(
    monkeypatch: pytest.MonkeyPatch, cancel_read: bool
) -> None:
    cleanup = asyncio.Event()

    class Stuck(_Process):
        def kill(self) -> None:
            cleanup.set()
            raise PermissionError

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.sleep(10)
            return b"", b""

    async def spawn(*args: str, **kwargs: Any) -> Stuck:
        return Stuck(b"", b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(runner, "_killpg", None)
    async with asyncio.timeout(4):
        task = asyncio.create_task(
            run_storcli(
                ["/c0", "show", "all"] if cancel_read else ["/c0/e252/s7", "stop", "locate"],
                binary_path="fake",
                use_sudo=False,
                timeout_seconds=0.01,
            )
        )
        await cleanup.wait()
        if cancel_read:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(StorcliCommandFailed, match="timed out") as err:
                await task
            assert err.value.write_sent is None
