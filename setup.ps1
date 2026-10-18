# ReelCutter 설치 스크립트 (Windows 10/11)
# 새 컴퓨터에서 setup.bat을 더블클릭하면 이 스크립트가 실행된다. 여러 번 실행해도 안전하다(이미 있는 것은 건너뜀).
#   1) Python 3.11+  2) ffmpeg  3) Claude Code  4) 파이썬 패키지  5) .env  6) Claude 로그인 확인
param([switch]$SkipLoginCheck)   # 점검용: 실제 Claude 호출(구독 사용량) 없이 실행
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Step($msg)  { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Ok($msg)    { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Warn($msg)  { Write-Host "  [!] $msg" -ForegroundColor Yellow }
function Fail($msg)  { Write-Host "  [X] $msg" -ForegroundColor Red }

function Refresh-Path {
    # winget으로 방금 설치한 프로그램을 이 창에서 바로 찾을 수 있게 PATH를 다시 읽는다
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user;$env:USERPROFILE\.local\bin"
}

function Has-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function Winget-Install($id, $name) {
    if (-not (Has-Winget)) {
        Fail "winget이 없어 $name 을(를) 자동 설치할 수 없습니다. Microsoft Store에서 '앱 설치 관리자(App Installer)'를 설치한 뒤 다시 실행하세요."
        return $false
    }
    Write-Host "  $name 설치 중... (몇 분 걸릴 수 있습니다)"
    winget install --id $id -e --accept-source-agreements --accept-package-agreements --silent
    Refresh-Path
    return $true
}

function Find-Python {
    # Microsoft Store 가짜 python(WindowsApps)은 제외하고, 실제로 실행되는 3.11 이상만 인정 (확인한 버전)
    foreach ($cmd in @("python", "py")) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        if (-not $c -or $c.Source -like "*WindowsApps*") { continue }
        try {
            $v = & $cmd -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($v -and [version]$v -ge [version]"3.11") { return $cmd }
        } catch { }
    }
    return $null
}

function Find-Claude {
    $c = Get-Command claude -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $default = Join-Path $env:USERPROFILE ".local\bin\claude.exe"
    if (Test-Path $default) { return $default }
    return $null
}

Write-Host "ReelCutter 설치를 시작합니다. 폴더: $Root" -ForegroundColor White
Refresh-Path

# 1) Python
Step "1/6 Python 3.11 이상"
$py = Find-Python
if (-not $py) {
    if (Winget-Install "Python.Python.3.11" "Python 3.11") { $py = Find-Python }
}
if ($py) { Ok ("Python " + (& $py --version)) } else {
    Fail "Python을 찾지 못했습니다. https://www.python.org/downloads/ 에서 설치할 때 'Add python.exe to PATH'를 체크하고, 이 창을 닫았다가 다시 실행하세요."
    exit 1
}

# 2) ffmpeg
Step "2/6 ffmpeg"
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Winget-Install "Gyan.FFmpeg" "ffmpeg" | Out-Null }
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { Ok "ffmpeg 있음" } else {
    Warn "ffmpeg가 아직 보이지 않습니다. 설치가 끝났다면 컴퓨터를 다시 시작하거나 이 창을 닫고 다시 실행하세요."
}

# 3) Claude Code (공식 설치 프로그램 = claude.exe. npm 설치본 claude.cmd는 인자가 깨질 수 있어 권장하지 않음)
Step "3/6 Claude Code"
$claude = Find-Claude
if (-not $claude) {
    Write-Host "  Claude Code 공식 설치 프로그램을 실행합니다..."
    try {
        Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
    } catch {
        Warn "Claude Code 설치 중 오류: $($_.Exception.Message)"
    }
    Refresh-Path
    $claude = Find-Claude
}
if ($claude) {
    Ok "Claude Code: $claude"
    if ($claude -like "*.cmd") { Warn "npm 설치본(claude.cmd)입니다. 문제가 생기면 공식 설치본으로 바꾸세요: irm https://claude.ai/install.ps1 | iex" }
} else {
    Warn "Claude Code를 찾지 못했습니다. 프로그램은 '복사·붙여넣기' 방식으로 쓸 수 있습니다."
}

# 4) 파이썬 패키지
Step "4/6 파이썬 패키지"
& $py -m pip install --upgrade pip --quiet --disable-pip-version-check
& $py -m pip install -r requirements.txt --quiet --disable-pip-version-check
if ($LASTEXITCODE -eq 0) { Ok "requirements.txt 설치 완료" } else { Fail "패키지 설치 실패 (위 오류를 확인하세요)"; exit 1 }

# 5) .env
Step "5/6 설정 파일(.env)"
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Ok ".env 만듦 (API 키는 넣지 않아도 됩니다)" } else { Ok ".env 이미 있음" }

# 6) Claude 로그인 확인
Step "6/6 Claude 구독 로그인 확인"
if ($SkipLoginCheck) {
    Warn "건너뜀 (-SkipLoginCheck)"
} elseif ($claude) {
    & $py scripts/check_claude_cli.py
    if ($LASTEXITCODE -ne 0) {
        Warn "아직 로그인이 안 된 것 같습니다."
        $ans = Read-Host "  지금 Claude Code를 열어 로그인할까요? (Y/N)"
        if ($ans -match "^[Yy]") {
            Write-Host "  Claude Code가 열리면: 로그인 방식에서 'Claude account with subscription' 선택 → 브라우저에서 승인 → 끝나면 /exit 입력" -ForegroundColor White
            Write-Host "  'ANTHROPIC_API_KEY를 쓸까요?'라고 물으면 No를 고르세요 (API 요금 방지)." -ForegroundColor White
            & $claude
            & $py scripts/check_claude_cli.py
        }
    }
} else {
    Warn "Claude Code가 없어 건너뜁니다."
}

Write-Host "`n설치가 끝났습니다. 'run.bat'을 더블클릭하면 프로그램이 브라우저에서 열립니다." -ForegroundColor Green
