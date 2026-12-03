#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Load LTK's patcher DLL into the game ourselves.

Vanguard 1.19.3.24 (25 Nov 2026) stopped the LTK patcher host from getting
``ltk_patcher_dll.dll`` into the game: the host still finds the game and
installs its window hook, but the DLL is never mapped ("DLL never attached
after 60s"), so the overlay never goes in (and Vanguard warns about the DLL).

The DLL itself is fine - it only needs someone to call ``LoadLibraryW`` in the
game. A plain remote thread does that and needs just PROCESS_CREATE_THREAD,
PROCESS_VM_OPERATION and PROCESS_VM_WRITE: no PROCESS_VM_READ and no module
snapshot, which are what Vanguard's handle callback strips. The DLL's DllMain
then takes it from there (host pipe handshake, host chain verification, hooks);
the host logs "dll attached" and the overlay works as usual.

Inject while the game is still suspended (the overlay manager holds it before
the patcher scans): the DLL has to run before the game opens its WADs, else it
joins too late to overlay anything.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from utils.core.logging import get_logger

log = get_logger()

PATCHER_DLL_NAME = "ltk_patcher_dll.dll"
PATCHER_SUBDIR = "patcher"
PATCHER_PIPE = r"\\.\pipe\ltk-patcher-pipe"

PROCESS_CREATE_THREAD = 0x0002
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_WRITE = 0x0020
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INJECT_ACCESS = (
    PROCESS_CREATE_THREAD | PROCESS_VM_OPERATION | PROCESS_VM_WRITE | PROCESS_QUERY_LIMITED_INFORMATION
)

MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
PAGE_READWRITE = 0x04
WAIT_TIMEOUT = 0x102
INJECT_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class Injection:
    """How the load went: ok, or why not (never raises)."""

    ok: bool
    pending: bool
    detail: str


def patcher_dll_paths() -> List[Path]:
    """``ltk_patcher_dll.dll`` of every LTK patcher delivery, newest first.

    LTK Manager keeps each delivery in ``<data>\\patcher\\<release digest>\\``.
    """
    paths: List[Path] = []
    try:
        from injection.overlay.ltk_data import ltk_data_candidates

        for data_dir in ltk_data_candidates():
            root = data_dir / PATCHER_SUBDIR
            if not root.is_dir():
                continue
            for child in root.iterdir():
                dll = child / PATCHER_DLL_NAME
                if dll.is_file():
                    paths.append(dll)
    except OSError as e:
        log.debug(f"[INJECT] Could not list the LTK patcher deliveries: {e}")
    try:
        paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        paths.sort(reverse=True)
    return paths


def latest_patcher_dll() -> Optional[Path]:
    """The patcher DLL LTK Manager last delivered (None: never delivered)."""
    paths = patcher_dll_paths()
    return paths[0] if paths else None


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.VirtualAllocEx.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD
    ]
    k32.VirtualAllocEx.restype = wintypes.LPVOID
    k32.WriteProcessMemory.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.LPCVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
    ]
    k32.WriteProcessMemory.restype = wintypes.BOOL
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k32.GetModuleHandleW.restype = wintypes.HMODULE
    k32.GetProcAddress.argtypes = [wintypes.HMODULE, wintypes.LPCSTR]
    k32.GetProcAddress.restype = ctypes.c_void_p
    k32.CreateRemoteThread.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, ctypes.c_size_t, ctypes.c_void_p,
        wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    k32.CreateRemoteThread.restype = wintypes.HANDLE
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.GetExitCodeThread.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeThread.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def patcher_pipe_available() -> bool:
    """Whether the patcher host is listening on its pipe.

    The DLL only connects once, from DllMain: injecting while no host is
    listening leaves a loaded-but-dead DLL, so wait for the pipe.
    """
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        handle = k32.CreateFileW(PATCHER_PIPE, 0xC0000000, 0, None, 3, 0, None)
        if not handle or handle == wintypes.HANDLE(-1).value:
            # ERROR_PIPE_BUSY (231): every listener instance is serving a DLL
            return ctypes.get_last_error() == 231
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle(handle)
        return True
    except OSError:
        return False


def _load_library_address(k32) -> Optional[int]:
    """Address of ``LoadLibraryW`` - shared by every process (kernel32 is a
    known DLL, mapped at the same base everywhere).

    Both Rose and the game are 64-bit, so the local address is usable as is.
    """
    handle = k32.GetModuleHandleW("kernel32.dll")
    if not handle:
        return None
    address = k32.GetProcAddress(handle, b"LoadLibraryW")
    return int(address) if address else None


def inject_dll(pid: int, dll_path: Path, timeout_s: float = INJECT_TIMEOUT_S) -> Injection:
    """``LoadLibraryW(dll_path)`` inside ``pid`` (never raises).

    A timeout is a success: the DLL's DllMain connects to the patcher host pipe
    and only returns once the host answered its handshake, so LoadLibraryW can
    sit there for a while - the host's "dll attached" line is what decides.
    """
    path = str(dll_path)
    if not os.path.isfile(path):
        return Injection(False, False, f"{path} does not exist")
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        # The game and the DLL are 64-bit: a 32-bit Rose needs the LTF launcher
        return Injection(False, False, "Rose is 32-bit, the game is 64-bit")
    try:
        k32 = _kernel32()
    except OSError as e:
        return Injection(False, False, f"kernel32: {e}")
    process = k32.OpenProcess(INJECT_ACCESS, False, pid)
    if not process:
        error = ctypes.get_last_error()
        return Injection(False, False, f"OpenProcess({pid}) failed (win32={error})")
    try:
        address = _load_library_address(k32)
        if address is None:
            return Injection(False, False, "could not resolve LoadLibraryW")
        payload = (path + "\0").encode("utf-16-le")
        # Freed by nobody: the game frees it when it exits (it is one short
        # path, and LoadLibraryW keeps no reference to it)
        remote = k32.VirtualAllocEx(process, None, len(payload), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
        if not remote:
            error = ctypes.get_last_error()
            return Injection(False, False, f"VirtualAllocEx failed (win32={error})")
        written = ctypes.c_size_t(0)
        if not k32.WriteProcessMemory(process, remote, payload, len(payload), ctypes.byref(written)):
            error = ctypes.get_last_error()
            return Injection(False, False, f"WriteProcessMemory failed (win32={error})")
        thread_id = wintypes.DWORD(0)
        thread = k32.CreateRemoteThread(process, None, 0, address, remote, 0, ctypes.byref(thread_id))
        if not thread:
            error = ctypes.get_last_error()
            return Injection(False, False, f"CreateRemoteThread failed (win32={error})")
        try:
            waited = k32.WaitForSingleObject(thread, int(timeout_s * 1000))
            if waited == WAIT_TIMEOUT:
                return Injection(True, True, "waiting for the patcher host handshake")
            # LoadLibraryW returns the module handle; 0 means DllMain failed
            code = wintypes.DWORD(0)
            k32.GetExitCodeThread(thread, ctypes.byref(code))
            if code.value:
                return Injection(True, False, f"LoadLibraryW returned 0x{code.value:X}")
            return Injection(False, False, "LoadLibraryW returned 0 (DllMain refused the load)")
        finally:
            k32.CloseHandle(thread)
    finally:
        k32.CloseHandle(process)


def inject_into_game(game, dll_path: Optional[Path] = None) -> Injection:
    """Inject the patcher DLL into a running game process (never raises)."""
    try:
        pid = int(game.pid)
    except (AttributeError, TypeError, ValueError):
        return Injection(False, False, "no game pid")
    path = dll_path or latest_patcher_dll()
    if path is None:
        return Injection(False, False, f"no {PATCHER_DLL_NAME} delivery found")
    if not patcher_pipe_available():
        return Injection(False, False, "the patcher host is not listening yet")
    started = time.monotonic()
    result = inject_dll(pid, path)
    log.debug(f"[INJECT] Patcher DLL injection into pid={pid} took {time.monotonic() - started:.2f}s: "
              f"{result.detail}")
    return result
