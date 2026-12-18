from __future__ import annotations

import asyncio
from typing import Any

import pytest

from megaraid_dashboard.storcli import (
    StorcliCommandFailed,
    StorcliNotAvailable,
    StorcliParseError,
    run_storcli,
)


class FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes, returncode: int) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr

    def kill(self) -> None:
        return None

    async def wait(self) -> None:
        return None


@pytest.mark.asyncio
async def test_successful_run_returns_parsed_dict(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    result = await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")

    assert result == {"Controllers": []}
    assert captured["argv"] == ("storcli64", "/c0", "show", "all", "J")


@pytest.mark.asyncio
async def test_non_zero_exit_raises_command_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        return FakeProcess(b"", b"adapter failed loudly", 12)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="adapter failed loudly"):
        await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")


@pytest.mark.asyncio
async def test_non_sudo_permission_denied_raises_command_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        return FakeProcess(b"", b"permission denied by device", 1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="permission denied by device"):
        await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")


@pytest.mark.asyncio
async def test_sudo_permission_denied_raises_not_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        return FakeProcess(b"", b"sudo: a password is required", 1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliNotAvailable, match="sudo access"):
        await run_storcli(["/c0", "show", "all"], use_sudo=True, binary_path="storcli64")


@pytest.mark.asyncio
async def test_sudo_storcli_permission_denied_raises_command_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        return FakeProcess(b"", b"storcli: permission denied by device", 1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="permission denied by device"):
        await run_storcli(["/c0", "show", "all"], use_sudo=True, binary_path="storcli64")


@pytest.mark.asyncio
async def test_invalid_json_raises_parse_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        return FakeProcess(b"not-json", b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliParseError):
        await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")


@pytest.mark.asyncio
async def test_file_not_found_raises_not_available(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        raise FileNotFoundError("missing storcli")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliNotAvailable):
        await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")


@pytest.mark.asyncio
async def test_sudo_prefix_is_added(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(
        ["/c0", "show", "all"],
        use_sudo=True,
        binary_path="/usr/local/sbin/storcli64",
    )

    assert captured["argv"][:3] == ("sudo", "-n", "/usr/local/sbin/storcli64")


@pytest.mark.asyncio
async def test_json_flag_is_always_last(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(["/c0", "show", "all"], use_sudo=False, binary_path="storcli64")

    assert captured["argv"][-1] == "J"


@pytest.mark.asyncio
async def test_locate_template_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(
            b'{"Controllers":[{"Command Status":{"Controller":0,"Status":"Success"}}]}', b"", 0
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(
        ["/c0/e2/s0", "start", "locate", "J"],
        use_sudo=False,
        binary_path="storcli64",
    )

    assert captured["argv"] == ("storcli64", "/c0/e2/s0", "start", "locate", "J")


@pytest.mark.asyncio
async def test_disallowed_command_is_rejected_before_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        raise AssertionError("subprocess should not be called for disallowed commands")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="not allowed"):
        await run_storcli(
            ["/c0/e2/s0", "start; rm -rf /", "locate", "J"],
            use_sudo=False,
            binary_path="storcli64",
        )


@pytest.mark.asyncio
async def test_whitelist_rejects_tokens_with_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        raise AssertionError("subprocess should not be called for malformed argv")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="not allowed"):
        await run_storcli(
            ["/c0/e2/s0 start", "locate", "J"],
            use_sudo=False,
            binary_path="storcli64",
        )


@pytest.mark.asyncio
async def test_show_drive_template_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(
        ["/c0/e2/s0", "show", "all", "J"],
        use_sudo=False,
        binary_path="storcli64",
    )

    assert captured["argv"] == ("storcli64", "/c0/e2/s0", "show", "all", "J")


@pytest.mark.asyncio
async def test_rebuild_status_template_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(
        ["/c0/e2/s0", "show", "rebuild", "J"],
        use_sudo=False,
        binary_path="storcli64",
    )

    assert captured["argv"] == ("storcli64", "/c0/e2/s0", "show", "rebuild", "J")


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["offline", "missing", "good"])
async def test_drive_set_templates_are_allowed(monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = argv
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(
        ["/c0/e2/s0", "set", verb, "J"],
        use_sudo=False,
        binary_path="storcli64",
    )

    assert captured["argv"] == ("storcli64", "/c0/e2/s0", "set", verb, "J")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "argv",
    [
        ["/c0/e2/s0", "set", "online", "J"],
        ["/c0/e2/s0", "delete", "missing", "J"],
        ["/c0", "set", "offline", "J"],
        ["/c0/e2/s0", "add", "hotsparedrive", "dgs=-1", "J"],
        ["/c0/e2/s0", "add", "hotsparedrive", "dgs=0", "force", "J"],
    ],
)
async def test_set_template_rejects_unknown_verbs(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    async def fake_create_subprocess_exec(
        *_argv: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        raise AssertionError("subprocess should not be called for disallowed commands")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="not allowed"):
        await run_storcli(argv, use_sudo=False, binary_path="storcli64")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "argv",
    [
        ["/c0/e2/s0", "spindown", "J"],
        ["/c0/e2/s0", "add", "hotsparedrive", "dgs=0", "J"],
    ],
)
async def test_advanced_drive_templates_are_allowed(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *args: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = args
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(argv, use_sudo=False, binary_path="storcli64")

    assert captured["argv"] == ("storcli64", *argv)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "argv",
    [
        ["/c0/fall", "show", "all", "J"],
        ["/c0/fall", "import", "J"],
        ["/c0/fall", "delete", "J"],
    ],
)
async def test_foreign_config_templates_are_allowed(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    captured: dict[str, tuple[str, ...]] = {}

    async def fake_create_subprocess_exec(
        *args: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        captured["argv"] = args
        return FakeProcess(b'{"Controllers":[]}', b"", 0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    await run_storcli(argv, use_sudo=False, binary_path="storcli64")

    assert captured["argv"] == ("storcli64", *argv)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "argv",
    [
        ["/c0/fall", "show", "J"],
        ["/c0/fall", "import", "preview", "J"],
        ["/c0/fall", "delete", "all", "J"],
        ["/c0/fall", "import", "securitykey=foo", "J"],
        ["/c0/vall", "import", "J"],
    ],
)
async def test_foreign_config_templates_reject_unknown_variants(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    async def fake_create_subprocess_exec(
        *_args: str,
        **_kwargs: Any,
    ) -> FakeProcess:
        raise AssertionError("subprocess should not be called for disallowed commands")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(StorcliCommandFailed, match="not allowed"):
        await run_storcli(argv, use_sudo=False, binary_path="storcli64")


@pytest.mark.parametrize("action", ["start", "stop"])
@pytest.mark.parametrize("extra", ["force", "J", "/c0/e252/s1", "all", "--help"])
async def test_locate_rejects_extra_arguments_before_spawn(monkeypatch, action, extra):
    async def forbidden(*args, **kwargs):
        raise AssertionError("Invalid locate command spawned a process")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    with pytest.raises(StorcliCommandFailed, match="not allowed"):
        await run_storcli(
            ["/c0/e252/s0", action, "locate", "J", extra],
            use_sudo=False,
            binary_path="storcli64",
        )
