# GPU runner

Experiments that need the GPU run on the owner's PC (RTX 3090, Windows, WSL2 Ubuntu) through a
GitHub self-hosted runner named `gpu` with the labels `self-hosted, linux, gpu`. The workflow
`.github/workflows/gpu.yml` ("GPU queue") runs the configurations listed in
`gpu/queue/<name>.yaml` one after another (`ir queue <name>`), commits each one separately
(params.yaml + dvc.lock + results, as `github-actions[bot]`) and copies the DVC cache to the
bucket. Two ways to stop it:

- **Soft stop, from anywhere:** set the flag `gpu/ENABLED` on the branch `gpu-control` to
  `false` (workflow "GPU switch"). The configuration in progress finishes and is committed;
  nothing further starts; the rest stay in the queue file for the next run.
- **Hard stop, at the PC:** close the Ubuntu window running the runner (or Ctrl+C in it).
  The configuration in progress is killed and not committed; it runs again next time.

## Why the flag is a file on a branch

Checked against GitHub's documentation on 2026-12-10:

- A repository variable can be read through REST (`GET /repos/{owner}/{repo}/actions/variables/{name}`),
  but only with a token that has the fine-grained permission "Variables" (read): GitHub App
  tokens and fine-grained personal access tokens. A workflow's `GITHUB_TOKEN` cannot be given
  it: the `permissions:` keys are `actions`, `artifact-metadata`, `attestations`, `checks`,
  `code-quality`, `contents`, `deployments`, `id-token`, `issues`, `discussions`, `packages`,
  `pages`, `pull-requests`, `security-events`, `statuses`, `vulnerability-alerts`; no
  `variables`. So a variable would need a stored personal token on the runner.
- A file read through the contents API needs only `contents: read`, which the workflow has.
  So the flag is the one-line file `gpu/ENABLED` (`true` / `false`) on the branch
  `gpu-control`, read before each configuration. A missing file or an unreadable flag counts
  as off.

## One-time setup (on-demand runner, the default)

The runner runs only while an Ubuntu window with `./run.sh` is open. No service, no systemd,
no Windows settings.

1. **WSL2 and the GPU.** In PowerShell: `wsl --install -d Ubuntu` (if not done), then
   `wsl -l -v` shows `Ubuntu` with VERSION 2. Install the normal NVIDIA driver on Windows (no
   driver inside Ubuntu). In Ubuntu, `nvidia-smi` must list the RTX 3090.
2. **Register the runner.** GitHub > the repository > **Settings** > **Actions** > **Runners** >
   **New self-hosted runner** > Linux, x64. Run the commands shown, in Ubuntu, in your home
   folder (`mkdir actions-runner && cd actions-runner`, the `curl` and `tar` lines, then
   `./config.sh --url … --token …`). Name it `gpu`; when asked for additional labels, type
   `gpu`. `self-hosted`, `Linux` and `X64` are added by GitHub.
3. **Forks:** Settings > Actions > General > *Fork pull request workflows in private
   repositories*: leave **Run workflows from fork pull requests** unticked (also *Send write
   tokens* and *Send secrets*). `gpu.yml` never sends a pull request to the GPU runner in any
   case: pull requests always run on `ubuntu-latest`.
4. **Create the flag:** Actions > **GPU switch** > **Run workflow** > state `on` > Run.

**Each time you want it to work:** open Ubuntu and run `cd ~/actions-runner && ./run.sh`.
It prints "Listening for Jobs". Leave the window open (the PC must not sleep). Closing the
window, or Ctrl+C, is the hard stop. GPU queue runs started while the window is closed wait
in GitHub and are cancelled after 24 hours.

**First test:** with `./run.sh` running, Actions > **GPU queue** > **Run workflow** > branch
`main`, queue `smoke`, runner `gpu` > Run. The log prints `nvidia-smi`; the job summary has
one row per configuration with the GPU reading.

**GPU memory.** A Windows desktop typically holds 2-3 GB of VRAM even when idle (2,755 MiB at
3% utilisation on this PC), and WSL sees it as used. So a queue states how much memory it
needs free, not a ceiling on what is used: `gpu_idle: {max_util: 15, min_free_mb: <n>}`.
Utilisation is the median of three samples one second apart, so a brief spike from the
desktop does not block the queue. (`max_mem_mb`, a ceiling on used memory, is still read in
old queue files.)

**Utilisation.** A desktop in active use commonly shows 10-30% utilisation (20% in run
48707014306, with 21,516 MiB still free), so `max_util` should only mean "nobody is training
or gaming": 50 is a good value. Size `min_free_mb` to the experiment (what its model and
batches need) and rely mainly on that. The smoke queue needs no GPU and uses
`max_util: 100, min_free_mb: 1000`.

**Clock.** The time window and the times in a run's record (`gpu/runs/<queue>/<id>.json`) use GitHub's clock (the
`Date` header of one API call; `clock_offset_s` records how far the PC was off), because the
WSL clock drifts, especially after the PC sleeps: in run 48680238993 it was about 2 minutes
behind. To correct WSL itself: `sudo hwclock -s` in Ubuntu, or `wsl --shutdown` in PowerShell
and reopen Ubuntu.

**Cleanup** (to stop using the PC for good, and before the repository is ever made public):
Settings > Actions > Runners > `gpu` > Remove (it shows the command, `./config.sh remove
--token …`, to run in `~/actions-runner`), then `rm -rf ~/actions-runner` and, if you like,
`rm -rf ~/.cache/info-retrieval` (the DVC cache the runner kept).

## Optional: always-on service

Only if the runner should pick up jobs without an open window. Steps 2-4 above first.

1. **systemd in WSL.** In Ubuntu: `sudo nano /etc/wsl.conf` and add
   ```
   [boot]
   systemd=true
   ```
   then in PowerShell `wsl --shutdown`, reopen Ubuntu; `systemctl is-system-running` answers
   (`running` or `degraded` are both fine).
2. **Keep WSL running.** WSL stops a distribution that has been idle (no open shell) for
   15 seconds by default, and the service with it. In Windows, create or edit
   `%UserProfile%\.wslconfig`:
   ```
   [general]
   instanceIdleTimeout=-1
   ```
   then `wsl --shutdown`. To start WSL at logon: Task Scheduler > Create Task > Triggers >
   *At log on*; Actions > Program `C:\Windows\System32\wsl.exe`, arguments
   `-d Ubuntu -e sleep infinity`; Conditions: untick *Start the task only if the computer is
   on AC power*.
3. **Install the service.** In `~/actions-runner`: `sudo ./svc.sh install`, then
   `sudo ./svc.sh start`, `sudo ./svc.sh status` (active). Uninstall with
   `sudo ./svc.sh stop && sudo ./svc.sh uninstall` before the cleanup above.
4. **Hard stop shortcuts:** copy `tools/windows/*.cmd` to the PC and make desktop shortcuts
   (`tools/windows/README.md`): `GPU runner off` stops the service, `GPU runner on` starts it.

## Daily use

**The owner's controls are two:** an Ubuntu window running `./run.sh`, and the GPU switch
(flag on / off). Queues are started by pushing a branch; nobody needs to click "Run workflow".

- **Starting a queue (agents, or anyone with push access):** push a branch named
  `gpu-run/<queue>/<id>` whose tip holds `gpu/queue/<queue>.yaml` and the code to run, e.g.
  `git push origin HEAD:gpu-run/e2_dense_long/1a2b3c`. The push starts the GPU queue on the GPU
  runner, live. Each configuration's results are committed to that branch, never to main, and
  at the end the job opens a pull request from the branch to main (or finds the open one); the
  owner merges it. The run waits for the runner if `./run.sh` is not running (up to 24 hours).
- **The pushed tip must not say `[skip ci]`:** GitHub starts no push workflow for such a commit,
  and the queue's own commits say it. To run a stopped `gpu-run` branch again by push, add a
  commit (for example a note in the queue file) and push that, under the same or a new
  `gpu-run/<queue>/<id>` name; or switch the GPU switch on. A branch whose work was continued on
  another branch of the same queue (the other contains it) is not restarted by the switch.
- **The flag is still read before every configuration.** Off: the configuration in progress
  finishes and is committed, the rest are `stopped-by-flag` and stay pending.
- **Switching on resumes everything pending:** Actions > **GPU switch** > `on` writes the flag
  and then starts the queue again on every `gpu-run/**` branch whose record `gpu/runs/<queue>/<id>.json` (or, on a branch made before those records, `gpu/last_run.json`) shows
  configurations not `ran` or `skipped-done` (or no record of that queue yet), unless a run
  for that branch is already waiting or running. Configurations already committed are skipped.
  So the routine is: start `./run.sh`, switch on, and everything pending runs; switch off, and
  the current configuration finishes and the rest wait.
- **A manual run** (Actions > GPU queue > Run workflow) still works: on any branch that is not
  `gpu-run/**` it first creates `gpu-run/<queue>/run-<run id>` and works there, then opens the
  pull request, as above.
- **Pull requests the job opens** need the repository setting Settings > Actions > General >
  Workflow permissions > **Allow GitHub Actions to create and approve pull requests** (off by
  default for a personal repository). Without it the job prints a notice and the branch waits
  for a pull request opened by hand. A pull request opened by the workflow's token starts its
  checks in an approval-required state: approve them on the pull request.
- **No loops:** the job's own commits and branch pushes use the workflow's token, and GitHub
  starts no workflow run for those (except dispatches, which only the GPU switch makes). CI
  and Model do not run on `gpu-run/**` pushes; CI runs on the pull request.

**Queue a grid.** Register the experiment as usual (`experiments/<id>.yaml`). Write
`gpu/queue/<name>.yaml`:

```yaml
window: {days: [mon, tue, wed, thu, fri], start: "08:00", end: "17:00", tz: America/New_York}
gpu_idle: {max_util: 50, min_free_mb: 12000}  # median GPU util % at most, free VRAM MiB at least
on_failure: stop        # or continue
dry_run: true           # for runs started by a pull request
pause: 0                # seconds between configurations
configurations:
  - {id: e2_dense_lr1, stage: evaluate@e2_dense_lr1, set: {runs.e2_dense_lr1: {<the run's params>}}}
  - {id: e2_dense_lr2, stage: evaluate@e2_dense_lr2, set: {runs.e2_dense_lr2.lr: 2.0e-5}}
```

`window: always` lets a configuration start at any time. `set` holds dotted `params.yaml`
keys; a value can be a whole mapping (a new run). The queue writes them into `params.yaml`
before `dvc repro <stage>`, so each result is committed with the parameters that made it.
Commit the queue file, then push the commit as `gpu-run/<queue>/<id>` (above). Running the same
queue again skips what is already committed, so after a stop, switching on is enough.

**Pull requests.** GitHub filters pull request paths on the pull request's whole diff, so
once a pull request changes anything under `gpu/`, every later push to it starts a GPU queue
run on `ubuntu-latest` (a dry run unless the queue file says `dry_run: false`).

**Soft stop and restart.**
- Web: Actions > **GPU switch** > Run workflow > `off` (or `on`). Or open the branch
  `gpu-control`, file `gpu/ENABLED`, edit (pencil), write `false` or `true`, commit.
- GitHub Mobile: the repository > Actions > **GPU switch** > Run workflow. Its default is
  `off`, so a run without choosing stops the queue. To switch on from the phone, choose `on`
  if the app offers the choice; otherwise use the web page in the phone's browser.
- Set to `on`, the switch also starts every pending `gpu-run/**` branch (above).

**Hard stop.** Close the Ubuntu window running `./run.sh` (with the optional service: the
desktop shortcut `GPU runner off`). While the runner is off, a GPU queue run waits in GitHub; after 24 hours waiting GitHub
cancels it. A job killed by the hard stop shows as failed or cancelled in Actions.

**Did it run? A green tick is not enough.** The run's name shows the queue and the runner.
The first line of the job summary (the run's page) says `N of M configurations ran`, with the
reason for each that did not. When none ran because of a stop, the run carries a yellow
warning annotation. The colour follows one rule:

- **Red** if a configuration failed, or if a manual, non-dry run ran nothing because the GPU
  was busy (a busy GPU on an unattended run is almost always a mistake in `gpu_idle` or a
  forgotten game).
- **Green with a warning** if nothing ran because of the flag or the time window: those are
  soft stops you asked for. Also for pull request runs and dry runs.
- **Green** otherwise, including when everything was already done (`skipped-done`).

**What each status in a run's record (`gpu/runs/<queue>/<id>.json`) and the job summary means.**

| Status | Meaning |
|---|---|
| `ran` | Ran and committed (its `commit`; `no change` if the result was identical) |
| `skipped-done` | Its result was already committed (params and dvc.lock up to date) |
| `stopped-by-flag` | Flag off: not started, nor any after it |
| `outside-window` | Outside the queue's time window: not started, nor any after it |
| `gpu-busy` | Median utilisation above `max_util` or free memory below `min_free_mb` (e.g. a game is running): not started, nor any after it. Its `gpu` field (and the summary's GPU column) gives the reading and the limits |
| `failed` | `dvc repro` or the commit failed; the queue stops unless `on_failure: continue` |
| `not-started` | After a failure, with `on_failure: stop` |
| `would-run` | Dry run: it would have started |

One GPU queue job runs at a time (`concurrency: gpu`, never cancelling the running one; up
to 100 more wait). Each configuration is committed on its own, so a stop loses at most the one
in progress. A job may run at most 23 hours (`timeout-minutes`: the workflow's token lasts 24
hours, and the last push needs it); split longer queues.

## Pipeline runs and CPU queues

`dvc repro` runs on the owner's PC through a queue; results arrive by pull request. Hosted
GitHub runners only lint and test pull requests (`ci.yml`); `experiments.yml` runs only when
started by hand.

- **The whole pipeline:** `git push origin HEAD:gpu-run/pipeline/<id>` runs
  `gpu/queue/pipeline.yaml`: one configuration, stage `*`, which is `dvc repro` of every stage
  not named `gpu_*` (and not `pairs_followup@*`, which read GPU outputs).
- **A CPU queue** sets `cpu: true` (no GPU idle check; `gpu_idle` is not read) and `threads`
  (default 6 of the 9900KS's 8 cores): every `dvc repro` gets `OMP_NUM_THREADS`,
  `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `NUMEXPR_NUM_THREADS`, `NUMBA_NUM_THREADS`,
  `RAYON_NUM_THREADS` set to it and `TOKENIZERS_PARALLELISM=false`. Configurations run one at
  a time, so the machine is never oversubscribed; WSL has about 15 GB of memory. A
  configuration's `stage` may name several targets separated by spaces; `single_item: true`
  runs just those stages without their upstream ones.
- **The flag and the switch apply as for GPU queues.**

## Result branches and dvc.lock

Each run writes its record to its own file, `gpu/runs/<queue>/<id>.json` (`<id>` is the part
of the branch name after the queue; a resumed run on the same branch updates that file), so
result branches do not conflict on it. `dvc.lock` is shared by design: two result branches
that change stages next to each other conflict there once the first is merged. The routine,
one command and one push:

1. On the branch: `uv run ir relock`. It merges `origin/main` into the branch with an ordinary
   merge commit, takes main's `dvc.lock` where it conflicts (and drops the old shared
   `gpu/last_run.json`), and stops if any other path still conflicts.
2. `git push origin HEAD:<the same gpu-run branch>`. The queue runs again: every stage of the
   branch whose entry main's lock lacks is re-run and re-recorded; the rest are skipped. The
   committed `metrics.json` files should come out unchanged; compare them before merging.

Never edit `dvc.lock` by hand.

## Audit trail

Every result on main can be traced to the run that made it:

- the `gpu-run/<queue>/<id>` branch keeps one commit per configuration, made by
  `github-actions[bot]` and naming the queue and configuration, with `dvc.lock` and `results/`;
- `gpu/runs/<queue>/<id>.json` on that branch (its own file, so two result branches never
  conflict on it) records the workflow run id, every configuration's outcome
  and the GPU reading;
- `dvc.lock` records the hash of every stage's code, parameters and outputs;
- each run's `provenance.json` records `runner` (the runner's name, OS, workflow, run id and
  branch; `local` outside Actions), next to the commit and package versions;
- the pull request from the branch shows all of it, and is merged by the owner.

## When a GPU job crashes

Every GPU queue job runs with `PYTHONFAULTHANDLER=1`, so a crash in native code (exit -11,
SIGSEGV) prints the Python stack of every thread in the log. `dense.load` prints each step
(`dense: ...`, flushed) and stops with a readable error when torch cannot use CUDA; a
registered GPU configuration never falls back to the CPU.

To find the cause, run the diagnose queue: Actions > **GPU queue** > **Run workflow** > queue
`diagnose`, runner `gpu`. It runs, each in its own process, the system checks (driver, WSL
libraries, which `libcuda` the loader finds, other copies, system CUDA packages), then
`cuInit` through ctypes and through `cuda.bindings`, torch, `torch.cuda.is_available()`, a
tensor op, fp16, cudnn, transformers, sentence-transformers and the model on CPU and CUDA, and
the same CUDA checks again in the candidate environments listed in `gpu/queue/diagnose.yaml`
(another torch build or cuda-bindings, an environment switch), each in a fresh virtual
environment, so the project's lock is unchanged. The job summary has one row per check (the
first failure of each environment in bold) and the run's record `gpu/runs/diagnose/<id>.json` holds the full output under
`diagnostics`. The run is red when a system check or a check in the project's own environment fails; the
other candidates are reported only. A candidate that passes everything is the one to move the
lock to, in a pull request.

**Run 48781129804 (Ubuntu 24.04.3 on WSL2, kernel 6.18.58.1, glibc 2.39, driver 610.88, RTX
3090).** `cuInit` was fine in every environment, both through ctypes and through
`cuda.bindings` (driver API 13030, one device), and the library mapped was WSL's own
(`/usr/lib/wsl/drivers/nv_dispig.inf_amd64_…/libcuda.so.1.1`). torch 2.15.0 crashed (signal 11) in every
environment, with cuda-bindings 13.5.1 or 13.3.1 and with `PYTORCH_NVML_BASED_CUDA_CHECK=1`:
already in `torch.__config__.show()` (native `torch._C._show_config()`), in
`torch.cuda.is_available()`, and even with the model on the CPU, so the fault is in torch
2.15.0's native code on this machine, not in the CUDA driver. torch 2.14.1 from PyPI (CUDA 13.0)
and torch 2.14.1+cu126 passed every check, the model on CUDA in fp16 included. The `gpu` group is
pinned to torch 2.14.1 from PyPI with the versions that environment resolved (cuda-toolkit
13.0.3.0, cuda-bindings 13.5.1, nvidia-cudnn-cu13 9.24.0.43, transformers 5.27.0,
sentence-transformers 6.3.0, tokenizers 0.23.3). torch 2.15.0 stays a candidate in
`gpu/queue/diagnose.yaml`, so a fixed release shows up as passing.

**Linux NVIDIA libraries inside WSL.** The same run found a Linux driver library
(`/usr/lib/x86_64-linux-gnu/libcuda.so.580.196.07`) and Ubuntu's apt CUDA 12.0 toolkit
(`libcudart12` and others) installed inside WSL. NVIDIA's CUDA on WSL guide says to install
only the Windows driver ("Do not install any Linux display driver in WSL"). They are not the
cause here: `ldconfig` lists `/usr/lib/wsl/lib/libcuda.so.1` first, the process maps WSL's
library, and the environment above passes. Removing them is **optional** and only tidies the
system; look first, then remove the packages the first two commands name:
```
dpkg -S /usr/lib/x86_64-linux-gnu/libcuda.so.580.196.07   # the package with the Linux driver library
dpkg -S /usr/lib/x86_64-linux-gnu/libcudart.so.12          # the apt CUDA 12.0 runtime
dpkg -l | grep -iE 'nvidia|cuda'                           # everything NVIDIA/CUDA from apt
sudo apt remove --purge <the packages named above>         # optional
sudo apt autoremove                                        # optional
```
Afterwards, `ls /usr/lib/wsl/lib` must still list `libcuda.so.1` (it comes from the Windows
driver, not from apt), and a `diagnose` run should pass as before.


The message "No file hash info found for ... It won't be created" before a stage's first run
is DVC saying that outputs which do not exist yet cannot be pulled; it is not an error (the
queue pulls with `--allow-missing`).

## Security

- **Private repository only.** Anyone who can run a workflow on this repository can run code
  on the PC as the runner's user. Before the repository is made public, remove the runner
  (Cleanup, above).
- What a job can do on the PC: anything the Ubuntu user running the runner can do (read and
  write its home folder, use the network, use the GPU). The Windows drives are visible from
  WSL under `/mnt/c`; jobs do not use them.
- Store no secrets on the runner (no tokens in `~/.bashrc`, no `gh auth login`, no Hugging
  Face login). A job receives what it needs from GitHub (`GITHUB_TOKEN`, the `HF_TOKEN`
  repository secret) and those disappear when it ends.
- **Anyone with push access to this repository can run code on the PC** while `./run.sh` is
  running and the flag is on: the owner, and the agents acting for him. A pushed `gpu-run/**`
  branch runs the workflow file of the pushed commit, so the workflow itself cannot restrict
  what such a push runs, and nothing here pretends to. Switching off stops new configurations;
  closing the `./run.sh` window stops everything. Pull requests (including from forks) never
  reach the GPU runner, and forks cannot push branches to this repository.

## Recovery

- **Job stuck "Queued":** the runner is offline or busy. Is an Ubuntu window running
  `./run.sh` (or, with the service, desktop `GPU runner status`)? On GitHub: Settings > Actions > Runners shows Idle / Active /
  Offline.
- **Runner offline although the service is active:** in Ubuntu
  `journalctl -u 'actions.runner.*' -n 50`. A runner that has not connected for a long time
  must be registered again (remove it on GitHub, `./config.sh remove`, repeat setup step 4).
- **WSL not running after a reboot** (service setup only): check the Task Scheduler task, or
  open Ubuntu once; the service starts with systemd.
- **Job stuck "In progress" after a hard stop:** cancel it in Actions (the run's page >
  Cancel workflow). The configuration that was running is not committed and runs next time.
- **A run reports `gpu-busy` every time:** read its `gpu` reading in the run's record `gpu/runs/<queue>/<id>.json`;
  lower the GPU load, or adjust `gpu_idle` in the
  queue file.
- **A push was rejected** (someone pushed to the branch meanwhile): the loop rebases before
  pushing; if it still fails, the configuration is `failed` and runs again next time.
