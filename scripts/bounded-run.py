#!/usr/bin/env python3
"""Bounded subprocess runner for every library tool that starts another program (LQA-001).

``run(argv, *, timeout, max_output, max_memory, cwd=None, env=None, stdin=None)`` starts one
program with no shell and returns ``Completed(returncode, stdout, stderr, peak_memory)``, or
raises ``BoundedError`` with a stable code. Every limit is enforced by the operating system or by
this process, never by the child's goodwill:

* **Wall-clock timeout** (``E-TIMEOUT``): the whole process tree is killed when it expires.
* **Output cap** (``E-OUTPUT``): stdout and stderr are drained concurrently; the tree is killed as
  soon as their combined size passes ``max_output``, so a chatty child cannot fill memory or disk.
* **Memory cap** (``E-MEMORY``):
  - Windows: the child starts suspended, is assigned to a Job Object with
    ``JOB_OBJECT_LIMIT_PROCESS_MEMORY`` (and ``JOB_OBJECT_LIMIT_JOB_MEMORY``) plus
    ``KILL_ON_JOB_CLOSE`` and an active-process cap, and only then resumes, so no grandchild can
    escape the job. Memory-limit notifications arrive on a completion port and are reported.
  - POSIX: ``RLIMIT_AS`` (and ``RLIMIT_CPU`` derived from the timeout) are set in the child before
    ``exec``; the child leads its own session so the whole group is killed on timeout or overflow.
* **Process tree** (``E-SPAWN`` when the program cannot start): closing the job (Windows) or
  killing the session (POSIX) leaves no stray descendant after return or failure.

The runner never deletes output files itself; callers write into temporary paths and remove them
when ``run`` raises, so a bounded failure leaves no partial artifact.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

DEFAULT_ACTIVE_PROCESSES = 64


class BoundedError(Exception):
    def __init__(self, code: str, message: str, *, stdout: bytes = b"", stderr: bytes = b"") -> None:
        self.code, self.stdout, self.stderr = code, stdout, stderr
        super().__init__(f"[{code}] {message}")


@dataclass(frozen=True)
class Completed:
    returncode: int
    stdout: bytes
    stderr: bytes
    peak_memory: int | None


class _Drain:
    """Concurrent bounded readers for stdout and stderr sharing one byte budget."""

    def __init__(self, process: subprocess.Popen, limit: int, on_overflow) -> None:
        self.limit, self.total, self.overflow = limit, 0, False
        self.buffers = {"stdout": bytearray(), "stderr": bytearray()}
        self.lock = threading.Lock()
        self.on_overflow = on_overflow
        self.threads = [threading.Thread(target=self._pump, args=(stream, name), daemon=True)
                        for stream, name in ((process.stdout, "stdout"), (process.stderr, "stderr"))]
        for thread in self.threads:
            thread.start()

    def _pump(self, stream, name: str) -> None:
        try:
            while chunk := stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536):
                with self.lock:
                    room = self.limit - self.total
                    self.buffers[name] += chunk[:max(room, 0)]
                    self.total += len(chunk)
                    if self.total > self.limit and not self.overflow:
                        self.overflow = True
                        self.on_overflow()
        except (OSError, ValueError):
            pass

    def join(self, deadline: float) -> None:
        for thread in self.threads:
            thread.join(max(0.0, deadline - time.monotonic()))


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")

    JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
    JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectAssociateCompletionPortInformation = 7
    JobObjectExtendedLimitInformation = 9
    JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT = 9
    JOB_OBJECT_MSG_JOB_MEMORY_LIMIT = 10
    CREATE_SUSPENDED = 0x00000004
    CREATE_NO_WINDOW = 0x08000000
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class JOBOBJECT_ASSOCIATE_COMPLETION_PORT(ctypes.Structure):
        _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", wintypes.HANDLE)]

    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.c_void_p]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CreateIoCompletionPort.restype = wintypes.HANDLE
    _k32.CreateIoCompletionPort.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    _k32.GetQueuedCompletionStatus.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                                               ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                               wintypes.DWORD]
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]

    class _Job:
        def __init__(self, max_memory: int | None, active_processes: int) -> None:
            self.handle = _k32.CreateJobObjectW(None, None)
            if not self.handle:
                raise BoundedError("E-SPAWN", f"CreateJobObject failed ({ctypes.get_last_error()})")
            self.port = _k32.CreateIoCompletionPort(INVALID_HANDLE_VALUE, None, None, 1)
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            flags = (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                     | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION)
            if max_memory:
                flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_JOB_MEMORY
                info.ProcessMemoryLimit = max_memory
                info.JobMemoryLimit = max_memory
            info.BasicLimitInformation.LimitFlags = flags
            info.BasicLimitInformation.ActiveProcessLimit = active_processes
            if not _k32.SetInformationJobObject(self.handle, JobObjectExtendedLimitInformation,
                                                ctypes.byref(info), ctypes.sizeof(info)):
                self.close()
                raise BoundedError("E-SPAWN", f"SetInformationJobObject failed ({ctypes.get_last_error()})")
            if self.port:
                assoc = JOBOBJECT_ASSOCIATE_COMPLETION_PORT(None, self.port)
                _k32.SetInformationJobObject(self.handle, JobObjectAssociateCompletionPortInformation,
                                             ctypes.byref(assoc), ctypes.sizeof(assoc))

        def adopt(self, process: subprocess.Popen) -> None:
            handle = wintypes.HANDLE(int(process._handle))  # noqa: SLF001 - Popen owns the handle
            if not _k32.AssignProcessToJobObject(self.handle, handle):
                error = ctypes.get_last_error()
                process.kill()
                raise BoundedError("E-SPAWN", f"AssignProcessToJobObject failed ({error})")
            if _ntdll.NtResumeProcess(handle) != 0:
                self.kill()
                raise BoundedError("E-SPAWN", "could not resume the suspended child")

        def kill(self) -> None:
            if self.handle:
                _k32.TerminateJobObject(self.handle, 0xC0000017 & 0xFFFFFFFF)

        def memory_limited(self) -> bool:
            if not self.port:
                return False
            hit = False
            code, key, overlapped = wintypes.DWORD(), ctypes.c_void_p(), ctypes.c_void_p()
            while _k32.GetQueuedCompletionStatus(self.port, ctypes.byref(code), ctypes.byref(key),
                                                 ctypes.byref(overlapped), 0):
                hit |= code.value in (JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT, JOB_OBJECT_MSG_JOB_MEMORY_LIMIT)
            return hit

        def peak_memory(self) -> int | None:
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            if _k32.QueryInformationJobObject(self.handle, JobObjectExtendedLimitInformation, ctypes.byref(info),
                                              ctypes.sizeof(info), None):
                return int(info.PeakJobMemoryUsed)
            return None

        def close(self) -> None:
            for name in ("handle", "port"):
                handle = getattr(self, name, None)
                if handle:
                    _k32.CloseHandle(handle)
                    setattr(self, name, None)


def _posix_limits(max_memory: int | None, timeout: float):
    def apply() -> None:
        import resource

        os.setsid()
        if max_memory:
            resource.setrlimit(resource.RLIMIT_AS, (max_memory, max_memory))
        cpu = int(timeout) + 1
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def run(argv: list[str], *, timeout: float, max_output: int, max_memory: int | None,
        cwd: Path | str | None = None, env: dict[str, str] | None = None, stdin: bytes | None = None,
        active_processes: int = DEFAULT_ACTIVE_PROCESSES) -> Completed:
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(item, str) for item in argv):
        raise BoundedError("E-SPAWN", "argv must be a non-empty list of strings (no shell)")
    if timeout <= 0 or max_output <= 0 or (max_memory is not None and max_memory <= 0):
        raise BoundedError("E-SPAWN", "limits must be positive")
    job = None
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        job = _Job(max_memory, active_processes)
        kwargs["creationflags"] = CREATE_SUSPENDED | CREATE_NO_WINDOW
    else:
        kwargs["preexec_fn"] = _posix_limits(max_memory, timeout)
    try:
        process = subprocess.Popen(argv, cwd=cwd, env=env, shell=False, stdin=subprocess.PIPE if stdin else
                                   subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    except OSError as exc:
        if job:
            job.close()
        raise BoundedError("E-SPAWN", f"cannot start {Path(argv[0]).name}: {exc}") from exc

    def kill_tree() -> None:
        if job:
            job.kill()
        else:
            try:
                os.killpg(process.pid, 9)
            except (ProcessLookupError, PermissionError):
                pass

    try:
        if job:
            job.adopt(process)
        drain = _Drain(process, max_output, kill_tree)
        if stdin:
            try:
                process.stdin.write(stdin)
                process.stdin.close()
            except OSError:
                pass
        timed_out = False
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree()
            process.wait()
        drain.join(time.monotonic() + 5)
        out, err = bytes(drain.buffers["stdout"]), bytes(drain.buffers["stderr"])
        peak = job.peak_memory() if job else None
        if timed_out:
            raise BoundedError("E-TIMEOUT", f"{Path(argv[0]).name} exceeded {timeout:g}s and was killed", stdout=out, stderr=err)
        if drain.overflow:
            raise BoundedError("E-OUTPUT", f"{Path(argv[0]).name} wrote more than {max_output} bytes and was killed",
                               stdout=out, stderr=err)
        memory_hit = job.memory_limited() if job else False
        if not job and max_memory and process.returncode != 0 and (b"MemoryError" in err or b"memory allocation" in err
                                                                   or process.returncode in (-9, -6, 137)):
            memory_hit = True
        if memory_hit and process.returncode != 0:
            raise BoundedError("E-MEMORY", f"{Path(argv[0]).name} hit the {max_memory} byte memory limit", stdout=out, stderr=err)
        return Completed(process.returncode, out, err, peak)
    finally:
        if process.poll() is None:
            kill_tree()
            process.wait()
        for stream in (process.stdout, process.stderr, process.stdin):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        if job:
            job.close()
