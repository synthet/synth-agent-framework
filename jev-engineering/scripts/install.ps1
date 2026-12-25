$ErrorActionPreference = 'Stop'
throw 'This is an old snapshot. Its installer would register the dropped MCP server jev-engineering. Use infra/jev.'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
uv sync --extra dev
& (Join-Path $Root '.venv\Scripts\python.exe') -m jev_engineering.install_config apply
Write-Output 'OK install'
