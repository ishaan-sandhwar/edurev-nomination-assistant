"""A memory limit on another process, set from outside it (Windows).

The PDFium helper (src/extraction/pdfium_helper.py) reads whatever was uploaded,
so a limit it sets on itself is a limit the file it is reading might get past. On
Windows the limit is put on a *job*: an object the system keeps, which the process
is placed in and cannot leave.

The job is given four rules:

* the process may commit no more than so many bytes - past that its allocations
  fail, and PDFium ends the process when one does;
* the job may hold one process, so the helper cannot start another program;
* a failure in the process ends it with no dialog box waiting for somebody to
  press a button on a server nobody is sitting at;
* when the last handle on the job closes, everything in it is ended. The server
  holds the only handle, so a server that ends - however it ends - takes its
  helper with it.

On Linux and macOS there is no job. The helper lowers its own address-space
limit as it starts (``pdfium_helper._limit_memory``) and watches for its parent
going; ``confine`` returns None there and the caller carries on.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

# Rights asked for on the process: enough to place it in a job, and no more.
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100

# JOBOBJECT_BASIC_LIMIT_INFORMATION.LimitFlags.
_LIMIT_ACTIVE_PROCESS = 0x0008
_LIMIT_PROCESS_MEMORY = 0x0100
_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x0400
_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

# The information class SetInformationJobObject is told the structure is.
_EXTENDED_LIMIT_INFORMATION = 9


def confine(pid: int, memory_bytes: int) -> int | None:
    """Place process ``pid`` in a new job limited to ``memory_bytes``.

    Returns the job's handle, which the caller keeps for as long as the process
    should live and hands to ``release`` afterwards. Returns None where there are
    no jobs, and when the job could not be made - logged once, since the helper
    then runs with a clock and no memory limit, and whoever runs the server should
    know.
    """
    if os.name != "nt":
        return None
    try:
        return _confine_on_windows(pid, memory_bytes)
    except OSError as error:
        logger.warning(
            "The PDF helper is running without a memory limit: the job could not be set up (%s).",
            error,
        )
        return None


def release(job: int | None) -> None:
    """Close the handle ``confine`` returned, which ends whatever is still in the job."""
    if job is None or os.name != "nt":
        return
    _kernel32().CloseHandle(job)


def _kernel32():
    """kernel32 with the argument and result types of the six calls used here."""
    import ctypes
    from ctypes import wintypes

    library = ctypes.WinDLL("kernel32", use_last_error=True)
    library.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    library.CreateJobObjectW.restype = wintypes.HANDLE
    library.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    library.SetInformationJobObject.restype = wintypes.BOOL
    library.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    library.OpenProcess.restype = wintypes.HANDLE
    library.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    library.AssignProcessToJobObject.restype = wintypes.BOOL
    library.CloseHandle.argtypes = [wintypes.HANDLE]
    library.CloseHandle.restype = wintypes.BOOL
    return library


def _limits_structure():
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, laid out as the system defines it."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    return ExtendedLimits


def _confine_on_windows(pid: int, memory_bytes: int) -> int:
    """Make the job, set its rules, and put the process in it."""
    import ctypes

    kernel32 = _kernel32()

    def failed(what: str) -> OSError:
        return ctypes.WinError(ctypes.get_last_error(), what)

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise failed("CreateJobObjectW")
    try:
        limits = _limits_structure()()
        limits.BasicLimitInformation.LimitFlags = (
            _LIMIT_ACTIVE_PROCESS
            | _LIMIT_PROCESS_MEMORY
            | _LIMIT_DIE_ON_UNHANDLED_EXCEPTION
            | _LIMIT_KILL_ON_JOB_CLOSE
        )
        limits.BasicLimitInformation.ActiveProcessLimit = 1
        limits.ProcessMemoryLimit = memory_bytes
        if not kernel32.SetInformationJobObject(
            job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise failed("SetInformationJobObject")

        process = kernel32.OpenProcess(_PROCESS_TERMINATE | _PROCESS_SET_QUOTA, False, pid)
        if not process:
            raise failed("OpenProcess")
        try:
            if not kernel32.AssignProcessToJobObject(job, process):
                raise failed("AssignProcessToJobObject")
        finally:
            kernel32.CloseHandle(process)
    except OSError:
        kernel32.CloseHandle(job)
        raise
    return job


__all__ = ["confine", "release"]
