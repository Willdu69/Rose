# Skins stopped applying after the Vanguard update — `ltk_patcher_dll.dll` warning

## Summary

Vanguard 1.19.3.24 (installed 25 Nov 2026) made League's anti-cheat filter the
handle operations third-party apps do on `League of Legends.exe`. The patcher
host `ltk_patcher_host.exe` (shipped by LTK Manager) still finds the game and
installs its window hook, but **the hook's DLL load never happens**: the game
runs, the host waits 60 s and logs `DLL never attached after 60s`, and the skin
stays vanilla. Vanguard also pops the "software interrupting the game" warning
naming the patcher DLL during the loading screen.

The DLL itself is fine. Rose now loads it into the game **itself** with a plain
remote `LoadLibraryW`, which needs only `PROCESS_CREATE_THREAD`,
`PROCESS_VM_OPERATION` and `PROCESS_VM_WRITE` — no `PROCESS_VM_READ` and no
`CreateToolhelp32Snapshot`, which are exactly what Vanguard strips. The DLL then
takes over as usual: host pipe handshake, host chain verification, hooks, and
the overlay goes in.

## Evidence

LTK Manager's own log (`%APPDATA%\dev.leaguetoolkit.manager\logs\ltk-manager.<date>.log`):

```
[ltk-host] game found; hook installed tid=1736 pid=28800
# 60 s later, no [ltk-dll] line ever appears
[ltk-host] DLL never attached after 60s
```

What a probe of the same game sees:

| Call | Result |
| --- | --- |
| `OpenProcess(PROCESS_VM_READ \| ...)` | succeeds |
| `CreateToolhelp32Snapshot(TH32CS_SNAPMODULE)` | fails, `win32=5` |
| remote `LoadLibraryW` | succeeds |

So the handle opens but its memory rights are gone: nothing can read the
remote module list or write a path, except the operations that do not need
`VM_READ`. That matches the hook failing (it needs the module snapshot to
decide the DLL is already loaded) and the plain remote thread working.

The game is **64-bit**, and so is `ltk_patcher_dll.dll` (`ltk_patcher-32` is a
release number, not a bitness). `kernel32.dll` is a known DLL mapped at the same
base in every process, so Rose (also 64-bit) can use its own `LoadLibraryW`
address in the game.

## The fix

`injection/overlay/game_inject.py` loads
`%APPDATA%\dev.leaguetoolkit.manager\patcher\<release digest>\ltk_patcher_dll.dll`
(the newest delivery; LTK Manager keeps one folder per release) into the game
with `CreateRemoteThread(LoadLibraryW)`.

Two timing rules, both handled by the overlay manager:

1. **The patcher host has to be listening first.** The DLL connects to
   `\\.\pipe\ltk-patcher-pipe` exactly once, from `DllMain`, and never retries;
   a DLL loaded while no host runs stays mapped and inert. `game_inject` checks
   the pipe before injecting and defers otherwise.
2. **The DLL has to be in before the game opens its WADs**, else it logs
   `joined too late, not overlaying`. `overlay_manager._hold_early_game` freezes
   the game as soon as the client creates it and injects while it is frozen;
   `_inject_patcher_dll` is idempotent per pid and is retried on every hold
   tick, so a deferred injection lands as soon as the pipe is up.

A game that appears later (a reconnect) is injected by
`_inject_patcher_dll_periodically` from the session loop (once a second) and by
`_wait_for_game_exit`.

The host's own path still works where Vanguard does not filter it: the DLL is
already loaded then and `LoadLibraryW` only bumps its refcount.

## What success looks like

`ltk-manager.<date>.log` shows the usual attach right after the injection:

```
[ltk-host] injecting dll
[ltk-host] dll attached pid=28800
[ltk-dll ... INFO] ltk_patcher_dll::entry: init in process
[ltk-dll ... INFO] ltk_patcher_dll::entry: overlay applied
```

Rose's log carries `[INJECT] Loaded the LTK patcher DLL into the game ourselves
(pid=…)` when the fallback fired, and nothing when LTK's hook got there first.

`ltk_patcher_dll::entry: joined too late, not overlaying` with no VRF code means
the injection came after the game had loaded: the patcher keeps working, but
that game cannot be patched without a restart (Rose restarts the game itself
when it was created before the patcher's scan).
