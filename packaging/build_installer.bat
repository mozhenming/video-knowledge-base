@echo off
REM 4.2 安装器构建脚本：pywebview launcher onefile 打包 + Inno Setup 编译
REM 用法：build_installer.bat（在 packaging\ 目录下执行；需 Inno Setup 6 的 iscc 在 PATH）

setlocal
cd /d "%~dp0\.."

echo [0/4] 清理 PyInstaller 解压泄漏（_MEI 防 TEMP 堆积）...
for /d %%D in ("%TEMP%\\_MEI*") do rd /s /q "%%D" 2>nul
REM 20261125 治本3：构建前清 _MEI（onefile 被杀泄漏的解压副本）
echo [1/4] 生成版本号（唯一来源 backend/app/__init__.py）...
set "VERSION="
for /f "delims=" %%v in ('".venv\Scripts\python.exe" packaging\write_version.py') do set "VERSION=%%v"
if "%VERSION%"=="" (
  echo 版本号读取失败，构建中止
  exit /b 1
)

echo [2/4] 构建前端 dist...
cd frontend && call npm run build && cd ..
if errorlevel 1 (
  echo [错误] 前端构建失败，请检查 Node.js 18+ 与 npm 报错
  exit /b 1
)

echo [3/4] PyInstaller 打包 launcher（onefile 窗口壳）...
.venv\Scripts\python.exe -m PyInstaller --noconfirm vkb.spec
REM 20261125 回归根治：显式 spec 模式。此前命令行模式 --noconfirm 会重新生成
REM vkb.spec，抹掉 hiddenimports（f2/yt_dlp/lightrag 等 15 项）与 yt-dlp
REM binaries 手动行——安装版下载/RAG 模块缺失（archive 实锤 grep=0）。
REM spec 内已含 onefile/windowed/name/datas/collect-all 等价配置。
if errorlevel 1 (
  echo [错误] PyInstaller 打包失败（请先 pip install pyinstaller）
  exit /b 1
)

echo [3.5/4] 收集组件 payload（v1.7.0 组件勾选页：demo/向量模型/ASR 模型）...
if not exist dist\vkb-setup mkdir dist\vkb-setup
rd /s /q dist\vkb-setup\vkb 2>nul
REM 20261127 audit: xcopy /E incremental never deletes stale chunks (8 SettingsView
REM in package, only 1 referenced) — clear target first to keep dist in sync
xcopy /E /I /Y dist\vkb dist\vkb-setup\vkb >nul
echo   已收集 vkb 程序（onedir 目录，启动零解压）
REM 本地向量模型（models/embedding/，存在才收——组件 skipifsourcedoesntexist 兜底）
if exist backend\models\embedding (
  xcopy /E /I /Y backend\models\embedding dist\vkb-setup\models\embedding >nul
  echo   已收集向量模型 models/embedding
) else (
  echo   [提示] 未找到 models\embedding——安装包将不含向量模型（组件自动跳过）
)
REM 本地转写模型（models/sensevoice/，约 254MB）
if exist backend\models\sensevoice (
  xcopy /E /I /Y backend\models\sensevoice dist\vkb-setup\models\sensevoice >nul
  echo   已收集转写模型 models/sensevoice
) else (
  echo   [提示] 未找到 models\sensevoice——安装包将不含转写模型（组件自动跳过）
)
REM 演示数据：构建机从安装实例 data/ 收集到 dist\vkb-setup\data\（缺失组件自动跳过，
REM 用户安装后也可在概览页一键灌入演示资料）
REM demo payload (20261118): iss needs dist\vkb-setup\demo\vkb.db
if exist packaging\demo_snapshot\vkb.db mkdir dist\vkb-setup\demo
if exist packaging\demo_snapshot\vkb.db copy /Y packaging\demo_snapshot\vkb.db dist\vkb-setup\demo\vkb.db >nul
REM 版本文档（iss core 必装 {app}\docs\CHANGELOG.md）——20261125 补：
REM 此前 bat 从不复制 docs，靠 vkb-setup 暂存残留滚（清理暂存即断链，iss 编译报缺）
if not exist dist\vkb-setup\docs mkdir dist\vkb-setup\docs
copy /Y docs\CHANGELOG.md dist\vkb-setup\docs\ >nul
echo [4/4] Inno Setup 编译...
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\iscc.exe"
if not exist "%ISCC%" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\iscc.exe"
"%ISCC%" packaging\vkb_setup.iss
if errorlevel 1 (
  echo [错误] Inno Setup 编译失败（请安装 Inno Setup 6 并加入 PATH）
  exit /b 1
)
echo 完成：packaging\Output\视频知识库-Setup-v%VERSION%.exe
endlocal
