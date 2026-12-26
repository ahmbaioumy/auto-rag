# Counting GitHub Actions Minutes for Gate Branch CI

No token is stored in this repository. Use your local authenticated `gh` CLI session.

> **Repository visibility:** The GitHub repository is **PUBLIC** since 2026-12-22 (owner decision).
> Track raw rounded-up minutes per job against the owner's 600 real-minute/month cap.
> (Public repositories do not apply the private-repo 2× Windows billing multiplier; the jq/PowerShell scripts still report raw rounded-up minutes per job.)

## 1. Find the run ID

```bash
gh run list --workflow gate-branch-ci.yml --limit 10
```

## 2. Sum rounded-up minutes per job (bash + jq)

Each started job is rounded **up** to the next whole minute (minimum 1 minute). Jobs missing `startedAt` or `completedAt` are skipped safely.

```bash
RUN_ID=<RUN_ID>
gh run view "$RUN_ID" --json jobs --jq '
  .jobs
  | map(select(.startedAt and .completedAt))
  | map({
      name: .name,
      conclusion: .conclusion,
      seconds: (
        ((.completedAt | fromdateiso8601) - (.startedAt | fromdateiso8601))
        | if . < 0 then 0 else . end
      )
    })
  | map(. + { rounded_up_min: (((if .seconds < 1 then 1 else .seconds end) + 59) / 60 | floor) })
  | . as $rows
  | ($rows[] | "\(.name)\t\(.conclusion)\t\(.seconds)s\t\(.rounded_up_min) min"),
    "TOTAL_ROUNDED_UP_MIN\t\($rows | map(.rounded_up_min) | add // 0)"
'
```

## 3. Sum rounded-up minutes per job (PowerShell)

```powershell
$runId = "<RUN_ID>"
$data = gh run view $runId --json jobs | ConvertFrom-Json
$totalMin = 0
foreach ($job in $data.jobs) {
    if (-not $job.startedAt -or -not $job.completedAt) { continue }
    $sec = [math]::Max(0, ([datetimeoffset]$job.completedAt - [datetimeoffset]$job.startedAt).TotalSeconds)
    $min = [int][math]::Ceiling([math]::Max(1, $sec) / 60.0)
    $totalMin += $min
    "{0,-40} {1,-10} {2,6:F0}s  {3,3} min" -f $job.name, $job.conclusion, $sec, $min
}
"TOTAL_ROUNDED_UP_MIN = $totalMin"
```

## 4. Check skipped tests and signal jobs

No artifacts are uploaded on this public repo. Open the run's **Summary** tab and job logs:
- Every skipped test is listed and counts as **NOT RUN**, never as PASS.
- Timing-sensitive jobs are marked **`signal`** (early signal only; never raise a time limit).
