$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
# Prefer the project virtual environment. A bundled dependency directory also works with the system Python.
$python = 'python'
if (Test-Path -LiteralPath '.venv\Scripts\python.exe') {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
} elseif (Test-Path -LiteralPath '.deps') {
    $env:PYTHONPATH = "$PSScriptRoot\.deps;$env:PYTHONPATH"
}
# Prompt privately when the launcher has no key. The Python server inherits the key from this process.
if (-not $env:OPENAI_API_KEY) {
    $secret = Read-Host 'Enter your OpenAI API key (hidden)' -AsSecureString
    if ($secret.Length -eq 0) { throw 'A key is required.' }
    $credential = [System.Net.NetworkCredential]::new('', $secret)
    $env:OPENAI_API_KEY = $credential.Password
    $secret.Dispose()
}
Write-Host 'Open http://127.0.0.1:8766 and select Track my order.'
# Bind to the loopback interface so the demo is reachable on this computer.
& $python -m uvicorn app:app --host 127.0.0.1 --port 8766
