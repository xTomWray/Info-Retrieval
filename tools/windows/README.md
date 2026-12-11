# GPU runner shortcuts for the Windows desktop

Only for the optional always-on service (`docs/GPU_RUNNER.md`); the default on-demand runner
needs none of this: closing its Ubuntu window is the hard stop.

Three files for the PC that hosts the GPU runner in WSL2 (setup: `docs/GPU_RUNNER.md`).

| File | Does |
|---|---|
| `GPU runner off.cmd` | **Hard stop.** Stops every `actions.runner.*.service` in WSL. A configuration in progress is killed and not committed; it runs again next time. |
| `GPU runner on.cmd` | Starts them again; queued GPU jobs (they wait up to 24 hours) are then picked up. |
| `GPU runner status.cmd` | Shows whether each runner service is active. Changes nothing. |

Each one calls `wsl.exe -u root` on the default WSL distribution, prints the resulting state and
waits for a key. No service name is written in them; to use another distribution, edit the
line `set DISTRO=` (e.g. `set DISTRO=Ubuntu-24.04`; `wsl -l -v` lists the names).

**On the desktop:** copy the three files to a folder on the PC (e.g. `C:\Tools\gpu-runner`),
right-click each > *Show more options* > *Send to* > *Desktop (create shortcut)*. Rename the
shortcuts if you like; double-click to use.

**Needs:** systemd enabled in the distribution and the runner installed as a service
(`sudo ./svc.sh install`), both in `docs/GPU_RUNNER.md` steps 2 and 5. These files were written
without a Windows machine to test them on.
