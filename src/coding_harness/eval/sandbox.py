"""Docker execution backend.

On Windows the Docker CLI lives inside WSL, so commands are proxied through
`wsl.exe -d <distro> -- docker ...` and host paths are converted to `/mnt/<drive>`.
On Linux the Docker CLI is used directly.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ExecResult:
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False


def _as_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class DockerSandbox:
    def __init__(self, distro: str | None = None) -> None:
        self.is_windows = os.name == "nt"
        self.distro = distro or os.environ.get("HARNESS_DOCKER_DISTRO", "Ubuntu-22.04")

    def _base_command(self) -> list[str]:
        if self.is_windows:
            return ["wsl.exe", "-d", self.distro, "--", "docker"]
        return ["docker"]

    def _container_path(self, path: Path) -> str:
        resolved = path.resolve()
        if not self.is_windows:
            return str(resolved)
        drive = resolved.drive.rstrip(":").lower()
        remainder = str(resolved)[len(resolved.drive):].replace("\\", "/")
        return f"/mnt/{drive}{remainder}"

    def isolation_args(self) -> list[str]:
        """Container hardening shared by session and one-shot runs."""
        user = os.environ.get("HARNESS_DOCKER_USER", "65534:65534").strip()
        args = [
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "256",
            "--memory",
            os.environ.get("HARNESS_DOCKER_MEMORY", "1g"),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,size=64m",
        ]
        if user:
            args += ["--user", user]
        return args

    def start_session(self, *, image: str, workspace: Path) -> str:
        args = [
            *self._base_command(),
            "run",
            "-d",
            "--rm",
            *self.isolation_args(),
            "--network",
            "none",
            "-v",
            f"{self._container_path(workspace)}:/workspace/repo",
            "-w",
            "/workspace/repo",
            image,
            "sleep",
            "infinity",
        ]
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if completed.returncode != 0:
            raise RuntimeError(f"failed to start container: {completed.stderr.strip()}")
        return completed.stdout.strip()

    def exec_in(
        self,
        container_id: str,
        command: str,
        *,
        timeout: int = 120,
    ) -> ExecResult:
        args = [
            *self._base_command(),
            "exec",
            container_id,
            "sh",
            "-lc",
            command,
        ]
        started = time.monotonic()
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            return ExecResult(
                returncode=completed.returncode,
                stdout=completed.stdout,
                stderr=completed.stderr,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except subprocess.TimeoutExpired as exc:
            return ExecResult(
                returncode=124,
                stdout=_as_text(exc.stdout),
                stderr=_as_text(exc.stderr),
                duration_ms=int((time.monotonic() - started) * 1000),
                timed_out=True,
            )

    def stop_session(self, container_id: str) -> None:
        subprocess.run(
            [*self._base_command(), "rm", "-f", container_id],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def run(
        self,
        *,
        image: str,
        workspace: Path,
        command: list[str],
        network: bool = False,
        timeout: int = 300,
        extra_mounts: tuple[tuple[Path, str], ...] = (),
        environment: dict[str, str] | None = None,
    ) -> ExecResult:
        args = [
            *self._base_command(),
            "run",
            "--rm",
            *self.isolation_args(),
            "-v",
            f"{self._container_path(workspace)}:/workspace/repo",
            "-w",
            "/workspace/repo",
        ]
        if not network:
            args += ["--network", "none"]
        for host_path, container_path in extra_mounts:
            args += ["-v", f"{self._container_path(host_path)}:{container_path}:ro"]
        for key, value in (environment or {}).items():
            args += ["-e", f"{key}={value}"]
        args += [image, *command]

        started = time.monotonic()
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            return ExecResult(
                returncode=completed.returncode,
                stdout=completed.stdout,
                stderr=completed.stderr,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except subprocess.TimeoutExpired as exc:
            return ExecResult(
                returncode=124,
                stdout=_as_text(exc.stdout),
                stderr=_as_text(exc.stderr),
                duration_ms=int((time.monotonic() - started) * 1000),
                timed_out=True,
            )