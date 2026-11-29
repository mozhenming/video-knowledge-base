# ============================================================
# 视频知识库 · 一键构建脚本（v1.8.4 取代 build_installer.bat）
# 用法：powershell -ExecutionPolicy Bypass -File packaging/build_installer.ps1 [-SkipFrontend] [-SkipPyInstaller]
# 流程：版本号 -> 前端构建 -> PyInstaller 打包 -> payload 收集 -> Inno 编译
# 任何一步失败立即中止并给排查指引（逐步可验证，UTF-8 无 cmd 解析坑）
# ============================================================
param(
    [switch]$SkipFrontend,
    [switch]$SkipPyInstaller
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot   # 仓库根
Set-Location $root
Write-Host "构建根目录：$root"

function Fail($msg) {
    Write-Host "[错误] $msg" -ForegroundColor Red
    exit 1
}

# ---- 1/5 版本号（唯一来源 backend/app/__init__.py）----
Write-Host "[1/5] 读取版本号..." -ForegroundColor Cyan
$version = & (Join-Path $root ".venv/Scripts/python.exe") (Join-Path $root "packaging/write_version.py")
if (-not $version) { Fail "版本号读取失败（packaging/write_version.py）" }
Write-Host "      版本：$version"

# ---- 2/5 前端构建 ----
if ($SkipFrontend) {
    Write-Host "[2/5] 跳过前端构建（-SkipFrontend）" -ForegroundColor Yellow
} else {
    Write-Host "[2/5] 前端构建 npm run build..." -ForegroundColor Cyan
    Push-Location (Join-Path $root "frontend")
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { Fail "npm run build 失败（需 Node.js 18+）" }
    } finally { Pop-Location }
}

# ---- 3/5 PyInstaller 打包 launcher ----
$exePath = Join-Path $root "dist/vkb.exe"
if ($SkipPyInstaller -and (Test-Path $exePath)) {
    Write-Host "[3/5] 跳过 PyInstaller（-SkipPyInstaller）" -ForegroundColor Yellow
} else {
    Write-Host "[3/5] PyInstaller 打包（onefile 窗口壳，约 3-6 分钟）..." -ForegroundColor Cyan
    # 20261118 审计修（D#5/D#16）：改走 vkb_release.spec 单一事实源——
    # 收集清单与冒烟 spec 同源；内联参数双轨漂移源根治；
    # CLI --collect-submodules 子进程会被 lightrag import 污染 argv（实测）
    & (Join-Path $root ".venv/Scripts/python.exe") -m PyInstaller --noconfirm (Join-Path $root "packaging/vkb_release.spec")
    if ($LASTEXITCODE -ne 0) { Fail "PyInstaller 打包失败" }
}

# ---- 4/5 payload 收集（组件勾选页对应内容物）----
Write-Host "[4/5] 收集组件 payload..." -ForegroundColor Cyan
$setupDir = Join-Path $root "dist/vkb-setup"
# 清残留 payload（首轮实测：Copy-Item 遇已存在的目标目录会嵌套出 sensevoice/sensevoice/ 双层
# ——组件装出错误路径，运行时扫描模型失败）
Remove-Item (Join-Path $setupDir "models") -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $setupDir "demo") -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $setupDir "docs") -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $setupDir | Out-Null
Copy-Item $exePath (Join-Path $setupDir "vkb.exe") -Force
Write-Host "      vkb.exe"

# 本地向量模型（models_vector 组件）
$embSrc = Join-Path $root "backend/models/embedding"
if (Test-Path $embSrc) {
    Copy-Item $embSrc (Join-Path $setupDir "models/embedding") -Recurse -Force
    Write-Host "      向量模型 models/embedding"
} else {
    Write-Host "      [提示] 无 models/embedding——models_vector 组件自动跳过" -ForegroundColor Yellow
}
# 本地转写模型（models_asr 组件）
$asrSrc = Join-Path $root "backend/models/sensevoice"
if (Test-Path $asrSrc) {
    Copy-Item $asrSrc (Join-Path $setupDir "models/sensevoice") -Recurse -Force
    Write-Host "      转写模型 models/sensevoice"
} else {
    Write-Host "      [提示] 无 models/sensevoice——models_asr 组件自动跳过" -ForegroundColor Yellow
}
# 演示数据快照（demo 组件；make_demo_snapshot.py 生成到 packaging/demo_snapshot/vkb.db）
# 快照卫生要求：只含演示行+admin，不含 secret.key/真实数据/密文（脚本内置卫生校验）
# 快照只收 vkb.db——演示不落磁盘（P0-4），library/ 磁盘文档不进包（文档页演示内容
# 由后端虚拟文档层从 DB 合成，见 docs.py）
$snapDb = Join-Path $root "packaging/demo_snapshot/vkb.db"
if (-not (Test-Path $snapDb)) {
    # P3 修（20261118）：无快照自动播种（此前只提示不生成，构建产物缺演示数据）
    Write-Host "      [播种] 无演示快照——make_demo_snapshot.py 自动生成（临时实例灌演示数据）..." -ForegroundColor Yellow
    & (Join-Path $root ".venv/Scripts/python.exe") (Join-Path $root "packaging/make_demo_snapshot.py")
    if ($LASTEXITCODE -ne 0) { Fail "演示快照生成失败（packaging/make_demo_snapshot.py）" }
}
if (Test-Path $snapDb) {
    New-Item -ItemType Directory -Force -Path (Join-Path $setupDir "demo") | Out-Null
    Copy-Item $snapDb (Join-Path $setupDir "demo/vkb.db") -Force
    Write-Host "      演示快照 demo/vkb.db"
} else {
    Fail "packaging/demo_snapshot/vkb.db 仍不存在——demo 组件无演示数据（构建不完整）"
}
# 版本文档（bug#1 修 20261118）：版本声明弹窗真源——安装形态 {app}\docs\CHANGELOG.md，
# 缺它弹窗退回内置简表（停在 v1.6.1）
$clSrc = Join-Path $root "docs/CHANGELOG.md"
if (-not (Test-Path $clSrc)) { Fail "docs/CHANGELOG.md 不存在——版本弹窗将退回内置简表" }
New-Item -ItemType Directory -Force -Path (Join-Path $setupDir "docs") | Out-Null
Copy-Item $clSrc (Join-Path $setupDir "docs/CHANGELOG.md") -Force
Write-Host "      版本文档 docs/CHANGELOG.md"

# ---- 5/5 Inno 编译 ----
Write-Host "[5/5] Inno Setup 编译..." -ForegroundColor Cyan
$iscc = Join-Path $env:LOCALAPPDATA "Programs/Inno Setup 6/ISCC.exe"
if (-not (Test-Path $iscc)) {
    $iscc = "C:/Program Files (x86)/Inno Setup 6/ISCC.exe"
}
if (-not (Test-Path $iscc)) { Fail "未找到 ISCC.exe（需安装 Inno Setup 6）" }
& $iscc (Join-Path $root "packaging/vkb_setup.iss")
if ($LASTEXITCODE -ne 0) { Fail "Inno 编译失败" }

Write-Host ""
Write-Host "构建完成：packaging/Output/视频知识库-Setup-v$version.exe" -ForegroundColor Green
Write-Host "（OutputBaseFilename 以 vkb_setup.iss 定义为准——如文件名不同请查 Output 目录）"
