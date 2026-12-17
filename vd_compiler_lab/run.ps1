# Use the bundled runtime in this workspace or Python 3.10+ on PATH.
$python = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = 'python' }
if ($args.Count -eq 1 -and $args[0] -eq '--verify') {
    & $python -B (Join-Path $PSScriptRoot 'verify.py')
} else {
    & $python -B (Join-Path $PSScriptRoot 'compile_vd.py') @args
}
exit $LASTEXITCODE
