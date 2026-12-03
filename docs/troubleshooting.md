# Troubleshooting

Start with the **Troubleshooting** panel in Rose's settings: it names most problems and how to fix them. If that doesn't help, collect a diagnostic report and ask on [Discord](https://discord.com/invite/roseskins) or open a [bug report](https://github.com/Alban1911/Rose/issues/new/choose).

## Diagnostic report

Use it when Rose is missing from the League client or skins don't load.

1. Reproduce the problem, and leave Rose and League open.
2. Right-click Rose's tray icon and choose **Diagnose Rose startup**.
3. A progress window shows the run (**Run in background** hides it). The report folder opens when it is done.

Reports are saved under `%LOCALAPPDATA%\Rose\logs\diagnostics\Rose-Diagnostics-<timestamp>-<id>`, apart from the ordinary logs. **Open Logs folder** in the progress window opens them. Each run has:

| File | Content |
| --- | --- |
| `report.txt` | The readable report |
| `report.json` | The same checks, for tools |
| `collector-status.txt` | Whether the run finished, failed, or timed out (after three minutes) |

The collector (Windows PowerShell 5.1, bundled with Rose) checks Windows and runtime differences, Pengu Loader's configuration and activation, the patcher files, relevant security events, process privileges, the bridge connection, and recent error excerpts. It only reads: it repairs nothing, doesn't restart League, and doesn't change security settings. The only network call is a clock check against `time.windows.com`. Reports are never uploaded.

When reading a report:

- `UNKNOWN` means a check couldn't run.
- A warning is a possible cause, not proof that the injection failed.
- Common credentials and profile paths are redacted, but read the report before you share it.

To run the collector by hand, run `assets\diagnostics\Diagnose-Rose.ps1` from Rose's folder. `-SkipNetworkChecks` skips the clock check.

## Rose won't start after an interrupted update

Rose stages each update beside the installation and keeps the previous version there.

1. Close any Rose windows.
2. Run `C:\Program Files\Rose.update\Recover-Rose.cmd` as administrator. For a custom install folder, it is in the sibling folder named `<install folder>.update`.
3. Open Rose again.

`update.log` in the same folder records what the recovery did.

Automatic updates keep the uninstaller you already have. To get the latest uninstall rules, install with the newest setup executable. Uninstalling can leave files Rose didn't install, and the update folder while it holds a recovery snapshot.

## Skins stopped applying after a Vanguard update

Since Vanguard 1.19.3.24 (25 Nov 2026) the patcher host can no longer load its
DLL into the game; Vanguard also warns about `ltk_patcher_dll.dll` on the
loading screen. Rose loads that DLL into the game itself, so check in order:

1. LTK Manager 1.33.0 or newer, with its patcher delivered
   (`%APPDATA%\dev.leaguetoolkit.manager\patcher\`).
2. Rose's log: `Loaded the LTK patcher DLL into the game ourselves (pid=…)`
   means the fallback fired; `Could not load the LTK patcher DLL` carries the
   Win32 error.
3. `access denied` on `OpenProcess` means Vanguard also blocked Rose: restart
   Rose after the Riot Client and Vanguard are up.
4. `joined too late, not overlaying` in LTK Manager's log means the game was
   already loading: restart the game, or let Rose hold it (Settings → Monitor
   Auto-Resume Timeout).

Details: [vanguard-patcher-dll-injection.md](vanguard-patcher-dll-injection.md).
