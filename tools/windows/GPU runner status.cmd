@echo off
rem Show whether each GitHub Actions runner service in WSL is active. Changes nothing.
rem Another WSL distribution than the default: put its name after DISTRO= (e.g. DISTRO=Ubuntu-24.04).
set DISTRO=
set "W=wsl.exe"
if not "%DISTRO%"=="" set "W=wsl.exe -d %DISTRO%"
%W% -u root -e sh -c "units=$(systemctl list-unit-files --no-legend --plain 'actions.runner.*.service' | cut -d' ' -f1); echo $units | grep -q . || echo 'No actions.runner service in this WSL distribution: see docs/GPU_RUNNER.md'; for u in $units; do echo $u: $(systemctl is-active $u); done"
pause
