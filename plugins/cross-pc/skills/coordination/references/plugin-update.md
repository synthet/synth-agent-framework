# Update Claude Code plugins on paired PCs (owner-requested only)

Use this when the owner asks to bring plugins on the peers up to date. It updates plugins that are already installed there.
Installing a new plugin, or removing one, is a separate decision.

1. **Compare first, read-only.** Per PC, read `plugins/installed_plugins.json` and `plugins/known_marketplaces.json` in the
   Claude folder, and the newest versions in the marketplace repositories. Leave out a plugin whose marketplace is a local
   folder on one PC: it is private to that PC.
2. **Get a yes that names the versions.** A release can land while a permission prompt waits. Offer "this version, or a
   newer patch release" as an option, so a late prompt doesn't force a second question.
3. **Tell the peers** over agent-mail that an update is running, and send the result when it is done.
4. **Run one command for all peers.** Every `ssh` call is its own permission prompt, and an unanswered prompt blocks the
   script until its time runs out. Send the script below as `powershell -NoProfile -NonInteractive -EncodedCommand <base64 of
   UTF-16LE>`, once per peer, joined with `;` in a single shell command. The prompt shows only encoded text, so save the
   readable script to a file first and tell the user where it is. If ssh can't connect or log in to a peer, "When ssh can't connect or log in" in
   [`remote-ops.md`](../../sync/references/remote-ops.md) says when the same script may go through Herdr.
5. **Read the printed lines, not the exit code:** some peers' shells turn every failure into exit 1. A plugin is done when
   `NOW` shows the approved version for both the list and the files. `STOP` means nothing was installed for that plugin.
6. **Report:** open sessions keep the old version until they restart or the user runs `/reload-plugins`. Nothing restarts them.
   On this PC, when the user asks you to run it in their open Herdr sessions, follow `references/herdr.md` of `agent-ops:session-fanout`.

```powershell
$want=[ordered]@{'<plugin>@<marketplace>'='<approved version>'}
$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
$c=Join-Path $env:USERPROFILE '.claude\plugins'; $f=Join-Path $c 'installed_plugins.json'
$b="$f.bak-" + (Get-Date -Format 'yyyy-MM-dd-HHmmss'); Copy-Item -LiteralPath $f -Destination $b; "BACKUP $(Test-Path $b)"
foreach($mk in ($want.Keys | ForEach-Object { ($_ -split '@')[1] } | Sort-Object -Unique)){
  $o=(& claude plugin marketplace update $mk 2>&1 | Out-String).Trim()
  if($LASTEXITCODE -ne 0){ "STOP marketplace $mk"; $o; exit 1 } }
$known=Get-Content (Join-Path $c 'known_marketplaces.json') -Raw | ConvertFrom-Json
foreach($id in $want.Keys){
  $n,$mk=$id -split '@'; $root=$known.$mk.installLocation
  if(-not (Get-Content $f -Raw | ConvertFrom-Json).plugins.$id){ "SKIP $id is not installed here"; continue }
  $src=((Get-Content (Join-Path $root '.claude-plugin\marketplace.json') -Raw | ConvertFrom-Json).plugins | Where-Object { $_.name -eq $n }).source
  $v='unknown'; if($src -is [string]){ $v=(Get-Content (Join-Path (Join-Path $root $src) '.claude-plugin\plugin.json') -Raw | ConvertFrom-Json).version }
  if($v -ne $want[$id]){ "STOP $id offers $v, approved $($want[$id])"; continue }
  $o=(& claude plugin update $id 2>&1 | Out-String).Trim(); "UPDATE $id exit $LASTEXITCODE | $(($o -split '\r?\n')[-1])"
  $e=@((Get-Content $f -Raw | ConvertFrom-Json).plugins.$id)[0]
  $fv=(Get-Content (Join-Path $e.installPath '.claude-plugin\plugin.json') -Raw | ConvertFrom-Json).version
  "NOW $id list=$($e.version) files=$fv" }
```

Undo: install the earlier version from the marketplace's history. The backup of the list shows which version and path each
plugin had; don't copy it back while a session is running.
