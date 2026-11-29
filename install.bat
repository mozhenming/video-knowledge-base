@echo off
chcp 936 >nul 2>nul
REM ============================================================
REM  视频收藏夹知识库管理器 · 一键安装脚本
REM  流程：检测 Python -> 创建 venv -> 安装依赖 -> 构建前端 -> 建库 -> 灌演示数据
REM  全程中文提示；任何一步失败会停下来并给出排查建议
REM ============================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"
set "PY_CMD="

echo ============================================================
echo   视频收藏夹知识库管理器 - 安装程序
echo ============================================================
echo.

REM ---- 第 1 步：检测 Python 3.10+ ----
echo [1/7] 检测 Python 环境...
where py >nul 2>nul
if %errorlevel%==0 (
    py -3.12 -c "import sys" >nul 2>nul && set "PY_CMD=py -3.12" && goto :py_ok
    py -3.11 -c "import sys" >nul 2>nul && set "PY_CMD=py -3.11" && goto :py_ok
    py -3.10 -c "import sys" >nul 2>nul && set "PY_CMD=py -3.10" && goto :py_ok
)
where python >nul 2>nul
if %errorlevel%==0 (
    python -c "import sys; exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
    if !errorlevel!==0 set "PY_CMD=python"
)
if "%PY_CMD%"=="" (
    echo.
    echo [错误] 未检测到 Python 3.10 或更高版本！
    echo 请先到 https://www.python.org/downloads/ 下载安装 Python 3.12
    echo 安装时务必勾选 "Add Python to PATH"
    echo.
    pause
    exit /b 1
)
:py_ok
for /f "delims=" %%v in ('%PY_CMD% -c "import sys; print(sys.version.split()[0])"') do echo       Python 版本：%%v

REM ---- 第 2 步：创建虚拟环境 ----
echo [2/7] 创建虚拟环境（.venv）...
if exist ".venv\Scripts\python.exe" (
    echo       已存在，跳过创建
) else (
    %PY_CMD% -m venv .venv
    if !errorlevel!==0 (echo       创建成功) else (
        echo [错误] 虚拟环境创建失败，请检查磁盘空间与权限
        pause & exit /b 1
    )
)

REM ---- 第 3 步：安装依赖（清华镜像）----
echo [3/7] 安装依赖（国内清华镜像，首次约 3-5 分钟）...
.venv\Scripts\python.exe -m pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple --quiet
.venv\Scripts\pip.exe install -r backend\requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple --quiet
if %errorlevel% neq 0 (
    echo.
    echo [错误] 依赖安装失败。常见原因：
    echo   1- 网络异常 - 重试本脚本；2- 杀毒软件拦截 - 允许后重试
    echo.
    pause & exit /b 1
)
REM f2 单独装（其版本钉死与 lightrag/mcp 冲突，必须 --no-deps；依赖已在清单内显式声明）
.venv\Scripts\pip.exe install f2==0.0.1.7 --no-deps -i https://pypi.tuna.tsinghua.edu.cn/simple --quiet
if %errorlevel% neq 0 (
    echo.
    echo [错误] f2 安装失败 - 重试本脚本
    echo.
    pause & exit /b 1
)
echo       依赖安装完成

REM ---- 第 4 步：构建前端页面（Node.js）----
echo [4/7] 构建前端页面（需 Node.js 18+，首次约 1-2 分钟）...
where npm >nul 2>nul
if %errorlevel% neq 0 (
    echo.
    echo [错误] 未检测到 Node.js/npm！前端页面必须构建后才能显示（否则网页空白）。
    echo   1- 到 https://nodejs.org/ 下载安装 Node.js 18 或更高版本
    echo   2- 重新运行本脚本
    echo.
    pause & exit /b 1
)
cd frontend
call npm install --silent
if %errorlevel% neq 0 (
    echo [错误] 前端依赖安装失败（npm install），请检查网络后重试本脚本
    cd .. & pause & exit /b 1
)
call npm run build --silent
if %errorlevel% neq 0 (
    echo [错误] 前端构建失败（npm run build）
    cd .. & pause & exit /b 1
)
cd ..
echo       前端构建完成

REM ---- 第 5 步：初始化数据库 ----
echo [5/7] 初始化数据库（建表 + 预置分类树）...
cd backend
..\.venv\Scripts\python.exe scripts\init_db.py
if %errorlevel% neq 0 (
    echo [错误] 数据库初始化失败
    cd .. & pause & exit /b 1
)
cd ..
echo       数据库就绪

REM ---- 第 6 步：灌入演示数据 ----
echo [6/7] 灌入演示数据（30+ 视频身份证、示例问答与搜索）...
cd backend
..\.venv\Scripts\python.exe scripts\seed_demo.py
if %errorlevel% neq 0 (
    echo [警告] 演示数据灌入未完全成功（不影响使用，应用仍可正常启动）
)
cd ..

REM ---- 第 7 步：检测内置模型就位（models 目录随安装包自带）----
echo [7/7] 检测内置模型就位...
echo       模型文件随安装包自带，无需下载；缺失时请完整解压安装包
cd backend
..\.venv\Scripts\python.exe -m app.services.model_scan check
if %errorlevel% neq 0 (
    echo [警告] 内置模型缺失 - 请完整解压安装包 - models 目录随包自带
    echo       也可自行放置模型文件到 backend\models\ 下 - 详见设置页
)
cd ..

echo.
echo ============================================================
echo   安装完成！
echo   下一步：双击 start.bat 启动，浏览器会自动打开
echo   登录账号：admin    密码：admin123（请尽快修改）
echo ============================================================
pause
