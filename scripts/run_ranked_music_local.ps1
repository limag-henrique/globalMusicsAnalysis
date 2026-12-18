param(
    [Parameter(Mandatory)]
    [ValidateSet('Catalog', 'Candidates', 'Lyrics', 'Genius', 'ImportAndReview')]
    [string]$Lane
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$runtime = 'data/runtime/kworb-kaggle-20261215'
$python = '.venv/Scripts/python.exe'
$log = Join-Path (Join-Path (Get-Location).Path $runtime) "scheduled-$Lane.log"
$complete = Join-Path $runtime 'scheduled-classification-complete.txt'
$env:PYTHONIOENCODING = 'utf-8'

function Write-PipelineLog([string]$Message) {
    for ($attempt = 0; ; $attempt++) {
        try {
            [IO.File]::AppendAllText($log, $Message + [Environment]::NewLine)
            return
        } catch [System.IO.IOException] {
            if ($attempt -ge 9) { throw }
            Start-Sleep -Milliseconds 200
        }
    }
}

function Invoke-Pipeline([string]$Name, [string[]]$Parameters = @()) {
    $nativeErrors = [IO.Path]::GetTempFileName()
    try {
        & $python -u "$runtime/$Name.py" @Parameters 2> $nativeErrors | ForEach-Object {
            Write-PipelineLog $_
            if ($Name -eq 'classify_candidates' -and $_ -match ': selected 0 candidates') {
                $script:emptyClassification = $true
            }
        }
        if ($LASTEXITCODE -ne 0) { throw "$Name exited with $LASTEXITCODE" }
    } finally {
        Get-Content -LiteralPath $nativeErrors | ForEach-Object {
            Write-PipelineLog $_
        }
        Remove-Item -LiteralPath $nativeErrors -ErrorAction SilentlyContinue
    }
}

function Test-Worker([string]$Pattern) {
    [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match $Pattern })
}

function Get-ActiveBatch([string]$WorkerPattern, [string]$ModelPattern) {
    # Cold candidate scans can exceed a minute before publishing a manifest.
    for ($attempt = 0; $attempt -lt 120; $attempt++) {
        $worker = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
            Where-Object { $_.CommandLine -match $WorkerPattern } |
            Sort-Object CreationDate | Select-Object -First 1
        if (!$worker) { return }
        $batch = Get-ChildItem "$runtime/candidate-assessments/$ModelPattern.json" |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($batch -and $batch.CreationTime -ge $worker.CreationDate) { return $batch }
        Start-Sleep -Seconds 2
    }
    throw "Active classifier has no batch manifest yet. The scheduler will retry."
}

try {
    if ($Lane -ne 'ImportAndReview' -and (Test-Path -LiteralPath $complete)) { exit 0 }
    Write-PipelineLog "$(Get-Date -Format o) $Lane started"
    switch ($Lane) {
        'Catalog' {
            $queue = Join-Path $runtime 'qwen-queue.csv'
            if ((Get-Content -LiteralPath $queue -TotalCount 2).Count -gt 1) {
                & "$PSScriptRoot/supervise_local_qwen.ps1" -SkipModelReview -PriorityOnly
                if ($LASTEXITCODE) { throw "Catalog supervisor exited with $LASTEXITCODE" }
            } elseif (!(Test-Worker 'classify_imported_lyrics_local\.py') -and
                      (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory -ge 4194304) {
                $freeKiB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory
                $gpuSlots = if ($freeKiB -ge 5767168) { 4 } elseif ($freeKiB -ge 4194304) { 3 } else { 2 }
                $gpuParameters = @(
                    '--reviewed-only', '--crosscheck-2b', '--blocked-first', '--model', '../Llama/models/Qwen3.5-4B-Q4_K_M.gguf',
                    '--device', 'Vulkan0', '--parallel', [string]$gpuSlots, '--limit', '500'
                )
                $cpuBatch = Get-ActiveBatch 'classify_candidates\.py.*--reuse-source-review' 'Qwen3.5-2B-*'
                if ($cpuBatch) {
                    $gpuParameters += @('--reserve-batch', $cpuBatch.FullName)
                }
                for ($slots = $gpuSlots; $slots -ge 2; $slots--) {
                    $gpuParameters[[Array]::IndexOf($gpuParameters, '--parallel') + 1] = [string]$slots
                    Write-PipelineLog "Qwen 4B GPU batch: up to 500 reviewed tracks, $slots slots"
                    try {
                        $script:emptyClassification = $false
                        Invoke-Pipeline 'classify_candidates' $gpuParameters
                        if ($script:emptyClassification) {
                            $recovery = 'PromiscuidadeMusical-Ranked-ImportAndReview'
                            if ((Get-ScheduledTask -TaskName $recovery).State -eq 'Ready' -and
                                (Get-ScheduledTaskInfo -TaskName $recovery).LastRunTime -lt (Get-Date).AddMinutes(-15)) {
                                Start-ScheduledTask -TaskName $recovery
                                Write-PipelineLog 'Empty Qwen queue: requested an early evidence refresh'
                            }
                        }
                        break
                    } catch {
                        if ($slots -eq 2) { throw }
                        Write-PipelineLog "GPU batch with $slots slots failed: $($_.Exception.Message)"
                    }
                }
            }
        }
        'Candidates' {
            $mutex = [Threading.Mutex]::new($false, 'Local\PromiscuidadeMusical-KworbKaggleCandidateSupervisor')
            $owned = $false
            try {
                try { $owned = $mutex.WaitOne(0) }
                catch [Threading.AbandonedMutexException] { $owned = $true }
                if ($owned -and !(Test-Worker 'classify_candidates\.py(?!.*--(?:validated-only|reviewed-only|overflow))')) {
                    $freeKiB = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory
                    $slots = if ($freeKiB -ge 5242880) { '3' } elseif ($freeKiB -ge 3145728) { '2' } else { '1' }
                    $batchLimit = '500'
                    Write-PipelineLog "Qwen candidate batch: up to $batchLimit tracks, $slots slots, $freeKiB KiB free"
                    $parameters = @('--limit', $batchLimit, '--parallel', $slots, '--reuse-source-review', '--blocked-first')
                    $gpuBatch = Get-ActiveBatch 'classify_candidates\.py.*--(?:reviewed-only|overflow)' 'Qwen3.5-4B-*'
                    if ($gpuBatch) {
                        $parameters += @('--reserve-batch', $gpuBatch.FullName)
                    } elseif ($freeKiB -ge 4194304) {
                        $parameters += '--gpu-headroom'
                    }
                    try {
                        Invoke-Pipeline 'classify_candidates' $parameters
                    } catch {
                        if ($slots -ne '3' -or $_.Exception.Message -match 'exited with -1$') { throw }
                        Write-PipelineLog "CPU batch with three slots failed, retrying with two: $($_.Exception.Message)"
                        $parameters[[Array]::IndexOf($parameters, '--parallel') + 1] = '2'
                        Invoke-Pipeline 'classify_candidates' $parameters
                    }
                    & "$PSScriptRoot/supervise_local_qwen.ps1" -AuditOnly -RankedAuditCatalog "$runtime/catalog-links.parquet"
                    if ($LASTEXITCODE) {
                        Write-PipelineLog "Local second review failed: $LASTEXITCODE"
                    }
                }
            } finally {
                if ($owned) { $mutex.ReleaseMutex() }
                $mutex.Dispose()
            }
        }
        'Lyrics' {
            if (!(Test-Worker 'acquire_preview\.py')) {
                Invoke-Pipeline 'acquire_preview' @('--all')
            }
            try {
                Invoke-Pipeline 'acquire_genius_fallback' @('--duration-recovery', '--limit', '100')
            } finally {
                Invoke-Pipeline 'acquire_genius_fallback' @('--alternate-sources', '--limit', '100')
            }
        }
        'Genius' {
            try {
                if (!(Test-Worker 'check_independent_lyrics\.py')) {
                    Invoke-Pipeline 'check_independent_lyrics' @('--limit', '50')
                }
            } finally {
                if (!(Test-Worker 'acquire_genius_fallback\.py')) {
                    try {
                        Invoke-Pipeline 'acquire_genius_fallback' @('--limit', '150')
                    } finally {
                        if (Test-Path "$runtime/candidate-source-review.csv") {
                            Invoke-Pipeline 'acquire_genius_fallback' @('--browser-repair', '--limit', '50')
                        }
                    }
                }
            }
        }
        'ImportAndReview' {
            $inputs = @(Get-Item "$runtime/universal_top_spotify_songs.csv") +
                @(Get-ChildItem "$runtime/kworb*/*.json", "$runtime/*repair*.csv" -File -ErrorAction SilentlyContinue)
            $signature = ($inputs | Sort-Object FullName | ForEach-Object {
                "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)"
            }) -join "`n"
            $stamp = Join-Path $runtime 'scheduled-import-inputs.txt'
            $previous = if (Test-Path -LiteralPath $stamp) { Get-Content -LiteralPath $stamp -Raw }
            if ($signature -ne $previous -or !(Test-Path "$runtime/rankings.parquet")) {
                & "$PSScriptRoot/ensure_research_postgres.ps1"
                if ($LASTEXITCODE -ne 0) { throw 'Local PostgreSQL is not ready for import' }
                if (Test-Path -LiteralPath $complete) { Remove-Item -LiteralPath $complete }
                if ($previous -or !(Test-Path "$runtime/rankings.parquet")) {
                    Invoke-Pipeline 'import_local'
                    Invoke-Pipeline 'import_postgres'
                } else {
                    try { Invoke-Pipeline 'verify_postgres_positions' }
                    catch { Invoke-Pipeline 'import_postgres' }
                }
                Invoke-Pipeline 'verify_postgres_positions'
                Set-Content -LiteralPath $stamp -Value $signature -Encoding UTF8 -NoNewline
            }
            if (Test-Path -LiteralPath $complete) { exit 0 }
            Invoke-Pipeline 'collect_spotify_durations' @('--limit', '100')
            Invoke-Pipeline 'collect_spotify_durations' @('--recheck-credits', '--limit', '50')
            Invoke-Pipeline 'collect_spotify_durations' @('--unresolved', '--limit', '100')
            Invoke-Pipeline 'replay_candidate_durations'
            Invoke-Pipeline 'review_independent_lyric_differences'
            Invoke-Pipeline 'review_candidate_sources'
            Invoke-Pipeline 'link_ranked_classifications'
            Invoke-Pipeline 'prioritize_ranked_classification'
            Invoke-Pipeline 'refresh_status'
            & $python "$PSScriptRoot/report_ranked_qwen_differences.py"
            if ($LASTEXITCODE) { Write-PipelineLog 'Cross-check report failed. Retry next cycle.' }
            $coverageCheck = @'
import sys
from pathlib import Path

import polars as pl


def qwen_scores(column):
    return pl.col(column).list.eval(pl.element().str.starts_with("Qwen")).list.any().fill_null(False)


rankings = pl.scan_parquet(Path(sys.argv[1]) / "rankings-analysis.parquet")
catalog_complete = pl.col("text_sha256").is_not_null() & qwen_scores("catalog_models")
candidate_complete = (
    pl.col("candidate_automated_review").eq("passed").fill_null(False)
    & pl.col("candidate_duration_review").eq("duration_compatible").fill_null(False)
    & qwen_scores("candidate_models")
)
remaining = (
    rankings.group_by("spotify_id")
    .agg((catalog_complete | candidate_complete).any().alias("complete"))
    .filter(pl.col("spotify_id").is_null() | ~pl.col("complete"))
    .select(pl.len())
    .collect()
    .item()
)
print(remaining)
'@
            $remaining = $coverageCheck | & $python - $runtime
            if ($LASTEXITCODE -ne 0) { throw 'Unable to verify classification coverage' }
            Write-PipelineLog "$(Get-Date -Format o) Remaining tracks: $remaining"
            if ([int]$remaining -eq 0) {
                & "$PSScriptRoot/ensure_research_postgres.ps1"
                if ($LASTEXITCODE -ne 0) { throw 'Local PostgreSQL is not ready for final verification' }
                Invoke-Pipeline 'verify_postgres_positions'
                Set-Content -LiteralPath $complete -Value (Get-Date -Format o) -Encoding UTF8
            }
        }
    }
    Write-PipelineLog "$(Get-Date -Format o) $Lane finished"
} catch {
    Write-PipelineLog "$(Get-Date -Format o) $Lane failed $($_.Exception.Message)"
    throw
}
