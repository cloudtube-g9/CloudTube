# 從自己的 Windows 電腦把 experiments 程式傳到實驗 EC2 並安裝。
# repo 是私有的，EC2 上不能直接 git clone，所以由電腦打包 commit 過的內容傳上去。
# 在 repo 根目錄的 PowerShell 執行：
#   .\experiments\deploy.ps1 -Nginx 35.155.18.183 -Loadgen 52.89.194.169 -Bucket cloudtube-exp-123456789012
# 實驗二有多台時用逗號分隔，壓測機第一台是 exp-loadgen-1：
#   .\experiments\deploy.ps1 -Nginx IP1,IP2,IP3 -Loadgen IP1,IP2,IP3 -Bucket cloudtube-exp-123456789012
# 程式改過之後再跑一次即可（會覆蓋 ~/CloudTube，影片與實驗紀錄不受影響）；只想更新程式不重裝加 -CopyOnly。
param(
    [Parameter(Mandatory)][string[]]$Nginx,
    [Parameter(Mandatory)][string[]]$Loadgen,
    [Parameter(Mandatory)][string]$Bucket,
    [string]$Key = "$env:USERPROFILE\.ssh\cloudtube-lab.pem",
    [switch]$CopyOnly
)
$ErrorActionPreference = "Stop"
$ssh = "C:\Windows\System32\OpenSSH\ssh.exe"
$scp = "C:\Windows\System32\OpenSSH\scp.exe"

# Windows OpenSSH 要求金鑰只有自己讀得到；把 Lab 下載的 labsuser.pem 複製一份並收緊權限
if (-not (Test-Path $Key)) {
    $pem = Join-Path (Split-Path (Get-Location) -Parent) "labsuser.pem"
    if (-not (Test-Path $pem)) { throw "找不到金鑰：$Key 或 $pem" }
    New-Item -ItemType Directory -Force (Split-Path $Key) | Out-Null
    Copy-Item $pem $Key
    icacls $Key /inheritance:r /grant:r "$($env:USERNAME):(R)" | Out-Null
}

# core.autocrlf=false：Windows 上的 git 預設會把換行改成 CRLF，bash 腳本在 Linux 上會跑不動
$tar = Join-Path $env:TEMP "cloudtube-exp.tar.gz"
git -c core.autocrlf=false archive --format=tar.gz -o $tar HEAD experiments pyproject.toml uv.lock .python-version
if ($LASTEXITCODE) { throw "git archive 失敗" }

foreach ($ip in $Nginx + $Loadgen) {
    & $scp -i $Key -o StrictHostKeyChecking=accept-new -q $tar "ubuntu@${ip}:/tmp/exp.tar.gz"
    & $ssh -i $Key "ubuntu@$ip" "mkdir -p ~/CloudTube && tar -xzf /tmp/exp.tar.gz -C ~/CloudTube"
    if ($LASTEXITCODE) { throw "傳到 $ip 失敗" }
    Write-Host "已傳到 $ip"
}
if ($CopyOnly) { return }

foreach ($ip in $Nginx) {
    Write-Host "安裝 nginx 快取（$ip）..."
    & $ssh -i $Key "ubuntu@$ip" "sudo bash ~/CloudTube/experiments/nginx/install.sh $Bucket > ~/install.log 2>&1 && curl -sk https://localhost/healthz || tail -20 ~/install.log"
}
foreach ($ip in $Loadgen) {
    Write-Host "安裝壓測機（$ip），需要幾分鐘..."
    & $ssh -i $Key "ubuntu@$ip" "sudo bash ~/CloudTube/experiments/loadgen/install.sh > ~/install.log 2>&1 && echo ok || tail -20 ~/install.log"
}

# 第一台壓測機要能 SSH 到其他機器（清快取、啟動 Locust worker）
& $scp -i $Key -q $Key "ubuntu@$($Loadgen[0]):.ssh/id_rsa"
& $ssh -i $Key "ubuntu@$($Loadgen[0])" "chmod 600 ~/.ssh/id_rsa"
Write-Host "完成"
