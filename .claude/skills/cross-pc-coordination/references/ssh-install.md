# Install a skill on a peer over SSH (owner-requested only)

Use only when the owner has asked for this in their own words. The default is a request the peer applies
itself (SKILL.md section 4). Windows OpenSSH usually starts `cmd.exe`, so send each stage as
`powershell -NoProfile -EncodedCommand <base64 of UTF-16LE>` and keep each script under about 6 KB
(cmd.exe caps a command line at 8191 characters). Quoting and stdin details:
[`../../cross-pc-sync/references/remote-ops.md`](../../cross-pc-sync/references/remote-ops.md).

Common head of both stages (fill in the placeholders from `cross_pc_ssh.py --peer <alias> locate`):

```powershell
$ErrorActionPreference='Continue'; $ProgressPreference='SilentlyContinue'; $env:GIT_TERMINAL_PROMPT='0'
$repo='<peer checkout of the framework>'; $sha='<merged commit>'
$wt=Join-Path $env:TEMP '<short temp name>'; $state=Join-Path $repo '.agent\local\setup'
$fw=Join-Path $wt 'scripts\agent_setup.py'
```

Stage 1, which changes no skill folder:

```powershell
git -C $repo fetch origin 2>&1 | Out-String          # moves only remote-tracking refs
git -C $repo cat-file -t $sha                          # must print: commit
if (-not (Test-Path $wt)) { git -C $repo worktree add --detach $wt $sha 2>&1 | Out-String }
# already applied? The owner or the peer's agent may have run it since the request.
Get-ChildItem (Join-Path $state 'runs') -Directory | Sort-Object Name | Select-Object -Last 3 | ForEach-Object Name
#   a run newer than the request: python $fw check --framework $wt --state $state --input <its receipt.json>
#   (ok true, drift []) means it is installed; report that run, remove $wt and stop without applying
Select-String -Path (Join-Path $state 'targets\*.json') -Pattern '<a skill it already owns>/SKILL.md' -List
python $fw plan --scope global --framework $wt --state $state --out (Join-Path $state 'plan-full.json')
# cut: keep operations whose relative path contains /<skill>/, update summary, write plan-cut.json,
# print each "action relative" and the LF-normalized SHA-256 of the skill's files in $wt
```

Run the cut as a short Python script passed base64-encoded to `python -c "import base64;exec(base64.b64decode('...'))"`,
with the paths as arguments. Nested PowerShell quoting breaks otherwise.

Go on only if the printed operations are exactly the list the owner approved (for example 8 `create`s, 0
conflicts) and the hashes equal the ones in the delivery note. Otherwise stop and show the owner.

Whenever you stop after stage 1, for any reason, remove the worktree in the same script
(`git -C $repo worktree remove $wt`). A worktree left at the merged commit invites a later apply from
it; one such stray apply hit 116 conflicts and rewrote a config file after the owner had already installed.

Stage 2. Right before applying, check again that nobody applied since your plan. A run folder newer than
`plan-cut.json` means stop: remove the worktree and report that run instead of applying.

```powershell
$plan=Get-Item (Join-Path $state 'plan-cut.json')
Get-ChildItem (Join-Path $state 'runs') -Directory | ? { $_.LastWriteTime -gt $plan.LastWriteTime } | Select Name, LastWriteTime
# any row: stop here, remove the worktree (last line below) and report
```

```powershell
$ap = python $fw apply --framework $wt --state $state --input (Join-Path $state 'plan-cut.json') 2>&1 | Out-String; $ap
# take "receipt" from the JSON line of $ap, then:
python $fw check --framework $wt --state $state --input <receipt>   # ok true, drift []
git -C $repo worktree remove $wt; Test-Path $wt                      # False
```

Remove the worktree on every exit path, including a refused or stopped apply, and confirm `Test-Path $wt` is
`False` before you report.

PowerShell prints git's progress on stderr as `NativeCommandError` blocks. That is noise. Read the git
lines inside them.
