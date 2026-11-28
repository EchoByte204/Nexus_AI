"""Explicit local Docker execution for user-supplied Python."""

import json
import os
import re
import shutil
import subprocess
import uuid
from threading import Event, Lock, Thread
from time import monotonic
from typing import BinaryIO

from .data_analysis import AnalysisError

IMAGE = re.compile(r"[a-z0-9][a-z0-9./:_-]*@sha256:[0-9a-f]{64}")
MAX_INPUT = 2 * 1024 * 1024
MAX_OUTPUT = 24_000
EXECUTION_SECONDS = 10
_RUN_LOCK = Lock()
HARNESS = """
import json
import sys
data = json.load(sys.stdin)
scope = {"__name__": "__main__", "rows": data["rows"], "columns": data["columns"]}
exec(compile(data["code"], "<nexus-analysis>", "exec"), scope)
"""


def configured() -> bool:
    return bool(IMAGE.fullmatch(os.environ.get("NEXUS_PYTHON_IMAGE", "")) and shutil.which("docker"))


def run(code: str, columns: list[str], rows: list[dict]) -> dict:
    image = os.environ.get("NEXUS_PYTHON_IMAGE", "")
    executable = shutil.which("docker")
    if not executable or not IMAGE.fullmatch(image):
        raise AnalysisError("Set a locally installed, digest-pinned NEXUS_PYTHON_IMAGE to enable isolated Python.")
    payload = json.dumps({"code": code, "columns": columns, "rows": rows}, allow_nan=False).encode()
    if len(payload) > MAX_INPUT:
        raise AnalysisError("The sandbox input exceeds 2 MiB. Select a smaller dataset.")
    if not _RUN_LOCK.acquire(blocking=False):
        raise AnalysisError("An isolated Python run is already active.")
    name = f"nexus-analysis-{uuid.uuid4().hex}"
    try:
        try:
            create = subprocess.run(
                [executable, "create", "--pull=never", "--name", name, "-i", "--network", "none", "--read-only",
                 "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges", "--memory", "160m", "--memory-swap", "160m",
                 "--cpus", "0.5", "--pids-limit", "32", "--user", "65534:65534", "--log-driver", "none",
                 image, "python", "-I", "-c", HARNESS],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AnalysisError("Docker did not respond. Start the local Docker engine and try again.") from error
        if create.returncode:
            raise AnalysisError("Docker could not create the sandbox. Check the configured image and local engine.")
        return _execute(executable, name, payload)
    finally:
        try:
            subprocess.run(
                [executable, "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=4, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        _RUN_LOCK.release()


def _execute(executable: str, name: str, payload: bytes) -> dict:
    reached_limit = Event()
    output = bytearray()

    def reader(pipe: BinaryIO) -> None:
        with pipe:
            while chunk := pipe.read1(4096):
                room = MAX_OUTPUT - len(output)
                output.extend(chunk[:room])
                if len(chunk) > room:
                    reached_limit.set()
                    break

    def writer(pipe: BinaryIO) -> None:
        try:
            with pipe:
                pipe.write(payload)
        except OSError:
            pass

    with subprocess.Popen(
        [executable, "start", "-a", "-i", name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    ) as process:
        receive = Thread(target=reader, args=(process.stdout,), daemon=True)
        send = Thread(target=writer, args=(process.stdin,), daemon=True)
        receive.start()
        send.start()
        deadline = monotonic() + EXECUTION_SECONDS
        status = "completed"
        while process.poll() is None:
            if reached_limit.wait(0.05):
                status = "output_limit"
                break
            if monotonic() >= deadline:
                status = "timeout"
                break
        if process.poll() is None:
            process.kill()
        process.wait(timeout=2)
        receive.join(1)
        if reached_limit.is_set():
            status = "output_limit"
        elif status == "completed" and process.returncode:
            status = "failed"
        return {"status": status, "output": output.decode("utf-8", errors="replace"), "exit_code": process.returncode}
