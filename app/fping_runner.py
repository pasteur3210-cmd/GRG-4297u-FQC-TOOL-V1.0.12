from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import os
import re
import subprocess
import sys


class FpingError(RuntimeError):
    pass


@dataclass
class PingResult:
    command: list[str]
    sent: int = 0
    received: int = 0
    lost: int = 0
    loss_percent: int = 100
    return_code: int = -1
    raw_output: str = ""
    parsed: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def passed(self) -> bool:
        return self.parsed and self.sent > 0 and self.lost == 0 and self.received == self.sent


def find_fping(resource_root: Path) -> Path:
    candidates = [
        resource_root / "tools" / "Fping.exe",
        resource_root / "Fping.exe",
    ]
    for path in candidates:
        if path.exists() and path.is_file():
            return path
    raise FpingError("找不到 tools/Fping.exe")


def parse_fping_output(output: str, command: list[str] | None = None, return_code: int = 0) -> PingResult:
    # Supports: Packets: Sent = 50, Received = 50, Lost = 0 (0% loss)
    pattern = re.compile(
        r"Sent\s*=\s*(\d+)\s*,\s*Received\s*=\s*(\d+)\s*,\s*Lost\s*=\s*(\d+)\s*"
        r"\(\s*(\d+)\s*%\s*loss\s*\)",
        re.IGNORECASE,
    )
    match = pattern.search(output or "")
    if not match:
        return PingResult(
            command=command or [],
            return_code=return_code,
            raw_output=output or "",
            parsed=False,
        )
    sent, received, lost, loss_percent = map(int, match.groups())
    return PingResult(
        command=command or [],
        sent=sent,
        received=received,
        lost=lost,
        loss_percent=loss_percent,
        return_code=return_code,
        raw_output=output or "",
        parsed=True,
    )


def run_fping(
    executable: Path,
    ip: str,
    count: int,
    timeout_value: int,
    process_timeout: int = 180,
) -> PingResult:
    command = [str(executable), ip, "-n", str(count), "-t", str(timeout_value)]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=process_timeout,
            creationflags=creationflags,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise FpingError(f"Fping執行超時：{process_timeout}秒") from exc
    except OSError as exc:
        raise FpingError(f"無法執行Fping：{exc}") from exc

    output = "\n".join(part for part in [completed.stdout, completed.stderr] if part)
    return parse_fping_output(output, command, completed.returncode)
