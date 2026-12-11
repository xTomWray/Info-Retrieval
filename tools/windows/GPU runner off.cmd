@echo off
rem HARD STOP: stop every GitHub Actions runner service in WSL. A configuration in progress is
rem killed and not committed; it runs again the next time the queue runs. Safe to double-click.
rem Another WSL distribution than the default: put its name after DISTRO= (e.g. DISTRO=Ubuntu-24.04).
set DISTRO=
set "W=wsl.exe"
if not "%DISTRO%"=="" set "W=wsl.exe -d %DISTRO%"
%W% -u root -e sh -c "units=$(systemctl list-unit-files --no-legend --plain 'actions.runner.*.service' | cut -d' ' -f1); echo $units | grep -q . || echo 'No actions.runner service in this WSL distribution: see docs/GPU_RUNNER.md'; for u in $units; do systemctl stop $u; echo $u: $(systemctl is-active $u); done"
pause
