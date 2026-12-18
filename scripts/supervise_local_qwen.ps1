param(
    [switch]$SkipModelReview,
    [ValidateRange(1, 16)]
    [int]$Parallel = 2,
    [switch]$PriorityOnly,
    [switch]$AuditOnly,
    [string]$RankedAuditCatalog
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$python = Join-Path $root '.venv/Scripts/python.exe'
$data = Join-Path $root 'data/runtime/local-lyric-classification'
$audit = Join-Path $data 'multi-qwen-audit'
$log = Join-Path $data 'supervisor-qwen.log'
$marker = Join-Path $data 'supervisor-last-audit.txt'
$modelMarker = Join-Path $data 'supervisor-last-model-review.txt'
$env:PYTHONIOENCODING = 'utf-8'
function Write-Status($message) {
    Add-Content -LiteralPath $log -Encoding utf8 -Value "$(Get-Date -Format o) $message"
}
function Invoke-LocalPython([string[]]$arguments) {
    & $python @arguments | ForEach-Object { Write-Status $_ }
    if ($LASTEXITCODE -ne 0) { throw "Python exit $LASTEXITCODE for $($arguments[0])" }
}
try {
    $worker = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match '[\\/]classify_imported_lyrics_local\.py' }
    $due = !(Test-Path -LiteralPath $marker) -or
        ((Get-Date).ToUniversalTime() - (Get-Item -LiteralPath $marker).LastWriteTimeUtc).TotalMinutes -ge 59
    if ((!$AuditOnly -and !$worker) -or $due) {
        Invoke-LocalPython @('scripts/report_local_lyric_classification.py')
    }
    if (!$AuditOnly -and !$worker) {
        $snapshot = Get-Content -LiteralPath (Join-Path $data 'resumo-qwen.json') -Raw | ConvertFrom-Json
        $open = [int]$snapshot.outcomes.pending + [int]$snapshot.outcomes.inference_error +
            [int]$snapshot.outcomes.context_limit + [int]$snapshot.outcomes.source_error +
            [int]$snapshot.outcomes.hash_mismatch
        if ($open -gt 0) {
            $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
            $arguments = @('-u','scripts/classify_imported_lyrics_local.py','--parallel',"$Parallel")
            $rankedQueue = 'data/runtime/kworb-kaggle-20261215/qwen-queue.csv'
            if (Test-Path -LiteralPath $rankedQueue) {
                $arguments += @('--priority-file',$rankedQueue)
                if ($PriorityOnly) {
                    $arguments += '--priority-only'
                }
            }
            $launch = @{
                FilePath = $python
                ArgumentList = $arguments
                WorkingDirectory = $root
                WindowStyle = 'Hidden'
                PassThru = $true
                RedirectStandardOutput = Join-Path $data "progress-supervised-$stamp.log"
                RedirectStandardError = Join-Path $data "error-supervised-$stamp.log"
            }
            $process = Start-Process @launch
            Write-Status "Worker retomado PID=$($process.Id) pendências=$open"
        }
    }
    if ($due) {
        Invoke-LocalPython @('scripts/queue_local_qwen_review.py')
        (Get-Date -Format o) | Set-Content -LiteralPath $marker -Encoding utf8
    }
    if ($SkipModelReview) { exit 0 }
    if ((Test-Path -LiteralPath $modelMarker) -and
        ((Get-Date).ToUniversalTime() - (Get-Item -LiteralPath $modelMarker).LastWriteTimeUtc).TotalMinutes -lt 59) { exit 0 }
    $otherAudit = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match '[\\/](compare_local_qwen_audit|classify_candidates)\.py' }
    if ($otherAudit) {
        Write-Status 'Segunda leitura adiada porque já há uma auditoria local ativa'
        exit 0
    }
    $freeKiB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory
    if ($freeKiB -lt 4194304) {
        Write-Status "Segunda leitura adiada por RAM livre: $freeKiB KiB"
        exit 0
    }
    $seen = @{}
    Get-ChildItem -LiteralPath $audit -Recurse -File -Filter 'Qwen3.5-*B-Q4_K_M-*.json' |
        ForEach-Object {
            $document = Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json
            foreach ($result in $document.results.PSObject.Properties) {
                $digest = $document.cases.PSObject.Properties[$result.Name].Value.text_sha256
                $key = "$($result.Name)/$digest"
                if ($result.Value.status -eq 'classified') { $seen[$key] = 3 }
                elseif (!$seen.ContainsKey($key)) { $seen[$key] = 1 }
                elseif ($seen[$key] -lt 3) { $seen[$key]++ }
            }
        }
    $selected = @{}
    $rankedKeys = @{}
    if ($RankedAuditCatalog) {
        $keys = & $python -c "import sys, polars as p; rows=p.read_parquet(sys.argv[1],columns=['catalog_id','text_sha256']).drop_nulls().unique(); print('\n'.join(f'{song}/{digest}' for song,digest in rows.iter_rows()))" $RankedAuditCatalog
        if ($LASTEXITCODE -ne 0) { throw 'Unable to read the ranked audit catalog' }
        foreach ($key in $keys) { $rankedKeys[$key] = $true }
    }
    $arguments = @('scripts/compare_local_qwen_audit.py','--device','none','--extras-only','--model',
        (Join-Path (Split-Path -Parent $root) 'Llama/models/Qwen3.5-2B-Q4_K_M.gguf'))
    foreach ($row in Import-Csv -LiteralPath (Join-Path $audit 'fila-revisao.csv')) {
        $key = "$($row.song_id)/$($row.text_sha256)"
        if ($RankedAuditCatalog -and !$rankedKeys.ContainsKey($key)) { continue }
        if ($seen[$key] -ge 3 -or $selected.ContainsKey($row.song_id)) { continue }
        $selected[$row.song_id] = $true
        $arguments += @('--extra-id',$row.song_id)
        if ($selected.Count -ge 2) { break }
    }
    if ($selected.Count) {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $stdout = Join-Path $audit "supervised-review-$stamp.log"
        $stderr = Join-Path $audit "supervised-review-$stamp.error.log"
        $quoted = $arguments | ForEach-Object { '"' + $_ + '"' }
        $review = Start-Process -FilePath $python -ArgumentList $quoted -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
        # Keep the process handle open so Windows PowerShell can read ExitCode after exit.
        $null = $review.Handle
        while (!$review.WaitForExit(10000)) {
            $available = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory
            if ($available -lt 2MB) {
                & "$env:WINDIR\System32\taskkill.exe" /PID $review.Id /T /F | Out-Null
                if ($LASTEXITCODE -ne 0 -and !$review.HasExited) { throw 'Unable to stop the audit subprocess' }
                $global:LASTEXITCODE = 0
                Write-Status "Segunda leitura interrompida com $available KiB livres; resultados já gravados preservados"
                exit 0
            }
        }
        if ($review.ExitCode -ne 0) { throw "Segunda leitura retornou $($review.ExitCode); consulte $stderr" }
        Get-Content -LiteralPath $stdout | ForEach-Object { Write-Status $_ }
    }
    (Get-Date -Format o) | Set-Content -LiteralPath $modelMarker -Encoding utf8
} catch {
    Write-Status "Falha: $($_.Exception.Message)"
    exit 1
}
