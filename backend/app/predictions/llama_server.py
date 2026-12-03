"""Manage a local llama.cpp ``llama-server`` process and stream chat completions from it.

The engine runs as a separate child process (never in the API process), at below-normal
priority, bound to 127.0.0.1 only. On Windows it is placed in a job object with
KILL_ON_JOB_CLOSE so it can never outlive the app, even after a crash.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

GiB = 1024**3


class EngineError(RuntimeError):
    """A user-facing problem with the local inference engine."""


class Cancelled(RuntimeError):
    pass


# --- Windows process / memory helpers ---------------------------------------------------
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t)
            for n in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                "PagefileUsage", "PeakPagefileUsage",
            )
        ]

    class _MEMSTATUS(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
            (n, ctypes.c_ulonglong)
            for n in (
                "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual",
            )
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _EXT_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT), ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]

    def process_memory(handle: int) -> dict | None:
        c = _PMC()
        c.cb = ctypes.sizeof(c)
        if not _k32.K32GetProcessMemoryInfo(wintypes.HANDLE(handle), ctypes.byref(c), c.cb):
            return None
        return {
            "working_set_gb": round(c.WorkingSetSize / GiB, 2),
            "peak_working_set_gb": round(c.PeakWorkingSetSize / GiB, 2),
            "private_gb": round(c.PagefileUsage / GiB, 2),
        }

    def system_memory() -> dict:
        m = _MEMSTATUS()
        m.dwLength = ctypes.sizeof(m)
        _k32.GlobalMemoryStatusEx(ctypes.byref(m))
        return {"total_gb": round(m.ullTotalPhys / GiB, 1), "free_gb": round(m.ullAvailPhys / GiB, 1)}

    def kill_with_parent(handle: int) -> object | None:
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _EXT_LIMIT()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = _k32.SetInformationJobObject(
            job, 9, ctypes.byref(info), ctypes.sizeof(info)  # JobObjectExtendedLimitInformation
        ) and _k32.AssignProcessToJobObject(job, wintypes.HANDLE(handle))
        return job if ok else None

    CREATION_FLAGS = 0x00004000 | 0x08000000  # BELOW_NORMAL_PRIORITY_CLASS | CREATE_NO_WINDOW
else:  # pragma: no cover - the app targets Windows; keep imports working elsewhere

    def process_memory(handle: int) -> dict | None:
        return None

    def system_memory() -> dict:
        return {"total_gb": None, "free_gb": None}

    def kill_with_parent(handle: int) -> object | None:
        return None

    CREATION_FLAGS = 0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class ServerSpec:
    command: list[str]  # executable (or test override), without arguments
    model: Path
    mmproj: Path
    ctx: int
    threads: int
    log_path: Path
    min_free_ram_gb: float = 2.5
    startup_timeout_s: float = 240.0

    def args(self, port: int) -> list[str]:
        return [
            *self.command,
            "-m", str(self.model), "--mmproj", str(self.mmproj),
            "--host", "127.0.0.1", "--port", str(port),
            "-c", str(self.ctx), "-np", "1", "-t", str(self.threads),
            "--reasoning", "off",          # Qwen3.5 thinks by default; we want the direct answer
            "--cache-ram", "0",            # default host prompt cache is 8 GB; not useful here
            "--ctx-checkpoints", "0",      # no recurrent-state snapshots (one-shot requests)
            "--image-max-tokens", "4096",
            "--no-webui",
        ]


@dataclass
class StreamResult:
    text: str
    timings: dict = field(default_factory=dict)
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    generated_tokens: int = 0


def _tail(path: Path, n: int = 12) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line for line in lines if line.strip()][-n:]


def explain_failure(lines: list[str]) -> str:
    text = "\n".join(lines).lower()
    if any(k in text for k in ("failed to allocate", "out of memory", "bad_alloc", "cannot allocate")):
        return (
            "Not enough memory to load the model. Close other applications (browser tabs, other "
            "models) and try again."
        )
    if "unknown model architecture" in text:
        return "This llama.cpp build does not support the model architecture. Re-run scripts\\install-qwen.ps1."
    if "failed to load model" in text or "gguf" in text and "error" in text:
        return "The model file could not be loaded (it may be incomplete). Re-run scripts\\install-qwen.ps1 to verify it."
    if "address already in use" in text or "couldn't bind" in text:
        return "The inference engine could not open its local port. Try again."
    detail = " | ".join(lines[-3:]) if lines else "no log output"
    return f"The inference engine stopped unexpectedly ({detail})."


class LlamaServer:
    def __init__(self, spec_factory: Callable[[], ServerSpec]):
        self._spec_factory = spec_factory
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._job_handle: object | None = None
        self.port: int | None = None
        self.state = "stopped"  # stopped | starting | ready | failed
        self.last_error: str | None = None
        self.started_at: float | None = None
        self.load_seconds: float | None = None
        self.last_used: float = 0.0
        self.busy = False

    # -- lifecycle --------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def is_ready(self) -> bool:
        return self.state == "ready" and self._alive()

    def ensure_started(self, cancel: threading.Event | None = None) -> None:
        with self._lock:
            if self.state == "ready" and self._alive():
                return
            if self._proc is not None and not self._alive():
                self._cleanup()
            spec = self._spec_factory()
            mem = system_memory()
            if mem.get("free_gb") is not None and mem["free_gb"] < spec.min_free_ram_gb:
                raise EngineError(
                    f"Only {mem['free_gb']} GB of RAM is free; loading the model needs about "
                    f"{spec.min_free_ram_gb} GB free (≈5.5 GB in use while running). Close other "
                    "applications and try again."
                )
            spec.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.port = free_port()
            self.state, self.last_error = "starting", None
            t0 = time.monotonic()
            logf = open(spec.log_path, "w", encoding="utf-8", errors="replace")
            try:
                self._proc = subprocess.Popen(
                    spec.args(self.port),
                    stdout=logf,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATION_FLAGS,
                )
            except OSError as exc:
                logf.close()
                self.state, self.last_error = "failed", f"Could not start the inference engine: {exc}"
                raise EngineError(self.last_error) from exc
            finally:
                if self._proc is not None:
                    logf.close()  # the child keeps its own handle
            handle = getattr(self._proc, "_handle", None)
            if handle is not None:
                self._job_handle = kill_with_parent(int(handle))
            log.info("Started llama-server pid=%s port=%s", self._proc.pid, self.port)

            deadline = t0 + spec.startup_timeout_s
            with httpx.Client(timeout=2.0) as client:
                while True:
                    if cancel is not None and cancel.is_set():
                        self.stop()
                        raise Cancelled()
                    if not self._alive():
                        self.state = "failed"
                        self.last_error = explain_failure(_tail(spec.log_path))
                        self._cleanup()
                        raise EngineError(self.last_error)
                    try:
                        if client.get(f"{self.base_url}/health").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    if time.monotonic() > deadline:
                        self.stop()
                        self.state = "failed"
                        self.last_error = "The model did not finish loading within the time limit."
                        raise EngineError(self.last_error)
                    time.sleep(0.25)
            self.state = "ready"
            self.started_at = time.time()
            self.load_seconds = round(time.monotonic() - t0, 1)
            self.last_used = time.monotonic()

    def _cleanup(self) -> None:
        self._proc = None
        self._job_handle = None
        self.port = None
        self.started_at = None

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                log.info("Stopped llama-server pid=%s", proc.pid)
            self._cleanup()
            if self.state != "failed":
                self.state = "stopped"

    def unload_if_idle(self, idle_s: int) -> bool:
        if idle_s <= 0 or self.busy or self.state != "ready":
            return False
        if time.monotonic() - self.last_used < idle_s:
            return False
        log.info("Unloading idle model after %ss", idle_s)
        self.stop()
        return True

    def memory(self) -> dict | None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return None
        handle = getattr(proc, "_handle", None)
        return process_memory(int(handle)) if handle is not None else None

    def info(self) -> dict:
        alive = self._alive()
        state = self.state if (alive or self.state in ("stopped", "failed")) else "stopped"
        return {
            "state": state,
            "pid": self._proc.pid if alive and self._proc else None,
            "load_seconds": self.load_seconds,
            "last_error": self.last_error,
            "busy": self.busy,
            "memory": self.memory() if alive else None,
        }

    # -- inference --------------------------------------------------------------------
    def chat_stream(
        self,
        body: dict,
        cancel: threading.Event,
        on_event: Callable[[str, dict], None],
        read_timeout_s: float = 900.0,
    ) -> StreamResult:
        """POST /v1/chat/completions with streaming; ``on_event('prompt'|'token', data)``."""
        if not (self.state == "ready" and self._alive()):
            raise EngineError("The model is not loaded.")
        payload = {**body, "stream": True, "return_progress": True}
        result = StreamResult(text="")
        timeout = httpx.Timeout(connect=5.0, read=read_timeout_s, write=60.0, pool=5.0)
        self.busy = True
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream(
                    "POST", f"{self.base_url}/v1/chat/completions", json=payload
                ) as resp:
                    # Closing the response from another thread aborts a blocking read, so a
                    # cancel takes effect immediately (llama-server stops the task on disconnect).
                    stop_watch = threading.Event()

                    def watch() -> None:
                        while not stop_watch.wait(0.2):
                            if cancel.is_set():
                                resp.close()
                                return

                    watcher = threading.Thread(target=watch, daemon=True)
                    watcher.start()
                    try:
                        if resp.status_code != 200:
                            resp.read()
                            raise EngineError(self._http_error(resp))
                        for line in resp.iter_lines():
                            if cancel.is_set():
                                raise Cancelled()
                            if not line.startswith("data: "):
                                continue
                            data = line[6:].strip()
                            if data == "[DONE]":
                                break
                            chunk = json.loads(data)
                            if "error" in chunk:
                                raise EngineError(f"Inference error: {chunk['error']}")
                            if "prompt_progress" in chunk:
                                pp = chunk["prompt_progress"]
                                result.prompt_tokens = pp.get("total")
                                on_event("prompt", pp)
                            for choice in chunk.get("choices") or []:
                                delta = (choice.get("delta") or {}).get("content")
                                if delta:
                                    result.text += delta
                                    result.generated_tokens += 1
                                    on_event("token", {"n": result.generated_tokens})
                                if choice.get("finish_reason"):
                                    result.finish_reason = choice["finish_reason"]
                            if chunk.get("timings"):
                                result.timings = chunk["timings"]
                    except (httpx.StreamClosed, httpx.ReadError, httpx.RemoteProtocolError) as exc:
                        if cancel.is_set():
                            raise Cancelled() from exc
                        if not self._alive():
                            self.state = "failed"
                            self.last_error = explain_failure(_tail(self._spec_factory().log_path))
                            self._cleanup()
                            raise EngineError(self.last_error) from exc
                        raise EngineError(f"Connection to the inference engine was lost: {exc}") from exc
                    finally:
                        stop_watch.set()
        except httpx.ReadTimeout as exc:
            raise EngineError("The model took too long to answer (read timeout).") from exc
        except httpx.ConnectError as exc:
            self.state = "failed"
            raise EngineError("Cannot connect to the inference engine.") from exc
        finally:
            self.busy = False
            self.last_used = time.monotonic()
        if cancel.is_set():
            raise Cancelled()
        return result

    @staticmethod
    def _http_error(resp: httpx.Response) -> str:
        try:
            detail = resp.json().get("error", {})
            msg = detail.get("message") if isinstance(detail, dict) else str(detail)
        except (ValueError, AttributeError):
            msg = resp.text[:300]
        if msg and "exceed" in msg.lower() and "context" in msg.lower():
            return "The image is too large for the model's context window. Lower the image size."
        return f"The inference engine rejected the request (HTTP {resp.status_code}): {msg}"


def default_threads() -> int:
    return max(1, (os.cpu_count() or 4) - 2)
