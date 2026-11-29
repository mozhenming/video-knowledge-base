; 视频知识库 Inno Setup 安装器脚本（v1.7.0 批次三：组件勾选页完整版）
; 编译：iscc packaging\vkb_setup.iss（需 Inno Setup 6；见 build_installer.ps1）
; 红线说明（2026-11-08）：GetDefaultDir 走 E 盘优先回退 %LOCALAPPDATA%（禁 C 盘 Program Files）
; v1.7.0 组件勾选页（grill 拍板）：
;   - core 必装：PyInstaller 单壳主程序（内嵌便携 Python 全依赖——免装 Python/Node.js）
;   - demo 可选：演示数据（新手先玩演示不动真实数据）
;   - models_vector 可选：本地向量模型（Harrier-OSS-270m int8 ONNX，640 维，CPU 可跑）
;   - models_asr 可选：SenseVoice 转写模型（约 254MB，CPU 可跑，中文准）
;   勾选说明含硬件条件；模型缺失时首启动自动配置链只配置已就位部分（设置页可补）
;
; v1.8.6 安装器生命周期（拓展计划）：
;   功能一「升级覆盖询问」：检测到已有库（data\vkb.db）时弹总勾选（默认不勾=沿用旧库）；
;     勾选=先问「要不要先备份旧库」→整套换新版出厂内容。覆盖边界=库全部
;     （data/含身份证/知识页/key/embedding 索引 + uploads/ + exports/ + video/ 视频文件）。
;     旧库一律先「移动」到 backup\ 再安装——安装中止旧库仍在（不毁旧库红线）。
;   功能二「卸载三选」：保留数据卸载 / 全部删除（二次确认+实数影响面） / 取消卸载。
;   自动化参数（测试用）：安装 /OVERWRITE=yes [/BACKUP=yes | /NOBACKUP=yes]；
;     卸载 /KEEPDATA=yes | /PURGEALL=yes（配合 /VERYSILENT）。

#define AppName "视频知识库"
#include "version.iss"
#define AppExe "vkb.exe"
#define BuildDir "..\dist\vkb-setup"

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimp.isl"

[Messages]
; v1.8.6 文案定稿（矩阵 D2 实测逮住）：Inno 自带 ConfirmUninstall 原文
; 「您确认要完全移除 %1 及其所有组件吗?」与三选「保留数据卸载」语义打架——
; 用户刚选完保留数据，又问「完全移除」极易误解为数据要没。改为消歧文案：
; 真正的数据去留在前一步三选已定，本步只是确认继续卸载程序。
ConfirmUninstall=继续卸载 %1 吗？（库数据保留与否已在上一步选定）

[Setup]
; v1.8.5：安装器自身图标=鲸鱼娘头肩版（卸载条目图标随主程序 exe，见 UninstallDisplayIcon）
SetupIconFile=../frontend/src/assets/brand/app-icon.ico
AppId={{7A5C9A1E-VKB-v17}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=video-knowledge-base
DefaultDirName={code:GetDefaultDir}
; 20261126 用户报障「升级安装没有路径选择页」：Inno 默认 DisableDirPage=auto
; —— 检测到本机已装同 AppId 即自动跳过路径页，升级/重装用户全程无法改路径
; （首装用户能看到，故一直没暴露）。显式 no 强制每趟都显示；默认值仍是
; GetDefaultDir 固化逻辑，不改 B-09 规避 /DIR 中文编码坑的初衷。
DisableDirPage=no
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=视频知识库-Setup-v{#AppVersion}
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\{#AppExe}
CloseApplications=yes

[Types]
Name: "full"; Description: "完整安装（含演示数据与全部本地模型，约 600MB）"
Name: "compact"; Description: "精简安装（仅主程序，模型与演示数据按需补）"
Name: "custom"; Description: "自定义安装"; Flags: iscustom

[Components]
Name: "core"; Description: "主程序（内嵌便携 Python 全依赖+DirectML GPU 加速，免装 Python/Node.js）"; Types: full compact custom; Flags: fixed
Name: "demo"; Description: "演示数据（新手先玩演示模式，不动真实数据）"; Types: full custom
Name: "models_vector"; Description: "本地向量模型（Harrier-OSS-270m，640 维，CPU 可跑，约 300MB）——本地检索开箱即用"; Types: full custom
Name: "models_asr"; Description: "本地转写模型（SenseVoice-Small，约 254MB，CPU 可跑，中文准）——视频转文字开箱即用"; Types: full custom

[Files]
; 主程序（core 必装）
; 20261125 治本2：onefile→onedir——程序为目录（vkb.exe + _internal\），启动零解压
; （不再向 %TEMP% 吐 653MB _MEI 副本）。exe 仍铺 {app}\vkb.exe，快捷方式/运行检查不变。
Source: "{#BuildDir}\vkb\{#AppExe}"; DestDir: "{app}"; Components: core; Flags: ignoreversion
Source: "{#BuildDir}\vkb\_internal\*"; DestDir: "{app}\_internal"; Components: core; Flags: recursesubdirs ignoreversion createallsubdirs
; 版本文档（core 必装——bug#1 修 20261118）：版本声明弹窗真源。
; 安装形态 PROJECT_ROOT={app}，_load_changelog 读 {app}\docs\CHANGELOG.md；
; 缺此文件弹窗退回内置简表（停在 v1.6.1）——源码部署的路径修复在安装形态要靠本行兑现
Source: "{#BuildDir}\docs\CHANGELOG.md"; DestDir: "{app}\docs"; Components: core; Flags: ignoreversion
; 演示数据（demo）
; 卸载链修（20261118 验证实锤）：demo 的 data\vkb.db 曾被卸载器当安装文件删掉——
; 违背「卸载保留用户数据」承诺。onlyifdoesntexist=已有库不覆盖（防重装毁用户数据），
; uninsneveruninstall=卸载保留（演示库=用户玩过的数据，交由「清除演示资料」自理）
; v1.8.6 覆盖询问后：勾选覆盖时旧库已被移入 backup\，本行 onlyifdoesntexist 自然放行新版出厂内容
Source: "{#BuildDir}\demo\*"; DestDir: "{app}\data"; Components: demo; Flags: recursesubdirs ignoreversion skipifsourcedoesntexist onlyifdoesntexist uninsneveruninstall
; 本地向量模型（models_vector）
Source: "{#BuildDir}\models\embedding\*"; DestDir: "{app}\models\embedding"; Components: models_vector; Flags: recursesubdirs ignoreversion skipifsourcedoesntexist
; 本地转写模型（models_asr）
Source: "{#BuildDir}\models\sensevoice\*"; DestDir: "{app}\models\sensevoice"; Components: models_asr; Flags: recursesubdirs ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; v1.8.6：原 [UninstallRun] 隐藏 echo 与三选语义冲突（runhidden 用户根本看不到）已删——
; 保留数据=写「你的数据在这里.txt」引导；全部删除=二次确认后整套清理
Type: files; Name: "{app}\{#AppExe}"

[Code]
// ============================================================
// v1.8.6 安装器生命周期：升级覆盖询问 + 卸载三选
// ============================================================

var
  OverwritePage: TWizardPage;
  OverwriteCheck: TNewCheckBox;
  OverwriteWanted: Boolean;
  BackupWanted: Boolean;
  StagingDir: String;
  PurgeAll: Boolean;
  StatsDataRoot: String;  // exe 自报的解析后数据根（中文路径以它为准）
  InstallOk: Boolean;     // ssPostInstall 达成=真；ssDone 时假=安装失败→回滚旧库
  MovedFrom: TArrayOfString;  // 已移动的 (src,dst) 对——失败回滚用
  MovedTo: TArrayOfString;
  MovedCount: Integer;

// ---- 数据布局 ----
// 库边界（grill 拍板「库=全部」）：{DataRoot}\data（身份证/知识页/key/embedding 索引）
//   + {DataRoot}\uploads（封面）+ {DataRoot}\exports（导出留档）+ {app}\video（视频文件）
// vkb.config.json 是 data_root 指针（基础设施配置）——两种路径都保留，自定义存储位置不失效

function DataRoot(): String;
// 数据根优先级：exe 自报（StatsDataRoot，中文路径可靠）> vkb.config.json 解析 > {app}
// 注意：LoadStringFromFile 是 (文件名, var AnsiString) 签名（探针实测）；
// vkb.config.json 中文路径是 UTF-8，ANSI 读取会乱码——只作兜底（exe 自报优先）
var
  SA: AnsiString;
  S, V: String;
  P, Q: Integer;
begin
  if (StatsDataRoot <> '') and DirExists(StatsDataRoot) then
  begin
    Result := StatsDataRoot;
    Exit;
  end;
  Result := ExpandConstant('{app}');
  if LoadStringFromFile(ExpandConstant('{app}\vkb.config.json'), SA) then
  begin
    S := SA;
    P := Pos('"data_root"', S);
    if P > 0 then
    begin
      V := Copy(S, P + 11, MaxInt);
      P := Pos(':', V);
      if P > 0 then
      begin
        V := Copy(V, P + 1, MaxInt);
        P := Pos('"', V);
        if P > 0 then
        begin
          V := Copy(V, P + 1, MaxInt);
          Q := Pos('"', V);
          if Q > 1 then
          begin
            V := Trim(Copy(V, 1, Q - 1));
            if (V <> '') and DirExists(V) then
              Result := V;
          end;
        end;
      end;
    end;
  end;
end;

function LibraryDbPath(): String;
begin
  Result := DataRoot() + '\data\vkb.db';
end;

function HasExistingLibrary(): Boolean;
begin
  Result := FileExists(LibraryDbPath());
end;

function MoveDirSafe(const Src, Dst: String; var Err: String): Boolean;
// 移动目录：同卷 rename 瞬时；跨卷/失败回落 robocopy /MOVE（自定义 data_root 可能异盘）。
// 源不存在=跳过成功。robocopy 退出码 0-7 都算成功（≥8 才是真失败）。
// 成功移动的对记入 MovedFrom/MovedTo——安装失败时回滚（不毁旧库红线）。
var
  ResultCode: Integer;
begin
  Result := True;
  if not DirExists(Src) then
    Exit;
  if RenameFile(Src, Dst) then
  begin
    SetArrayLength(MovedFrom, MovedCount + 1);
    SetArrayLength(MovedTo, MovedCount + 1);
    MovedFrom[MovedCount] := Src;
    MovedTo[MovedCount] := Dst;
    MovedCount := MovedCount + 1;
    Exit;
  end;
  if Exec('robocopy.exe', '"' + Src + '" "' + Dst + '" /MOVE /E /R:1 /W:1 /NFL /NDL /NJH /NJS',
          '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode < 8) then
  begin
    SetArrayLength(MovedFrom, MovedCount + 1);
    SetArrayLength(MovedTo, MovedCount + 1);
    MovedFrom[MovedCount] := Src;
    MovedTo[MovedCount] := Dst;
    MovedCount := MovedCount + 1;
    Exit;
  end;
  Err := '无法移动旧库目录：' + Src + #13#10 +
         '（被占用/权限不足/磁盘故障——旧库保持原样，安装已中止）';
  Result := False;
end;

procedure RollbackMoved();
// 安装失败回滚：把已移动的旧库目录整套移回原位（逆序）。不毁旧库红线。
var
  I: Integer;
  Err: String;
begin
  for I := MovedCount - 1 downto 0 do
    MoveDirSafe(MovedTo[I], MovedFrom[I], Err);
  MovedCount := 0;
  if StagingDir <> '' then
  begin
    DelTree(StagingDir, True, True, True);
    StagingDir := '';
  end;
end;

procedure RemoveLibraryDirs(const Root: String);
// 整套移除库目录（卸载「全部删除」用；保留数据卸载绝不调用）
begin
  DelTree(Root + '\data', True, True, True);
  DelTree(Root + '\uploads', True, True, True);
  DelTree(Root + '\exports', True, True, True);
  DelTree(ExpandConstant('{app}\video'), True, True, True);
  DelTree(ExpandConstant('{app}\backup'), True, True, True);
  DelTree(ExpandConstant('{app}\logs'), True, True, True);
  DeleteFile(ExpandConstant('{app}\vkb.config.json'));
end;

// ---- 统计（全删确认的实数影响面——查库统计，不写死）----

function ParseJsonInt(const S, Key: String): Integer;
var
  P, I: Integer;
  V: String;
begin
  Result := 0;
  P := Pos('"' + Key + '"', S);
  if P = 0 then
    Exit;
  V := Copy(S, P + Length(Key) + 2, MaxInt);
  P := Pos(':', V);
  if P = 0 then
    Exit;
  V := Trim(Copy(V, P + 1, MaxInt));
  I := 1;
  while (I <= Length(V)) and (V[I] >= '0') and (V[I] <= '9') do
    I := I + 1;
  if I > 1 then
    Result := StrToIntDef(Copy(V, 1, I - 1), 0);
end;

function JsonUnescape(const V: String): String;
// 解 JSON 字符串转义：\\ -> \ ，\uXXXX -> 字符（Chr 大码位探针实测可用）
var
  I, Code: Integer;
  Hex: String;
begin
  Result := '';
  I := 1;
  while I <= Length(V) do
  begin
    if (V[I] = '\') and (I < Length(V)) then
    begin
      if V[I + 1] = 'u' then
      begin
        Hex := Copy(V, I + 2, 4);
        if Length(Hex) = 4 then
        begin
          Code := StrToIntDef('$' + Hex, -1);
          if Code >= 0 then
          begin
            Result := Result + Chr(Code);
            I := I + 6;
            Continue;
          end;
        end;
      end
      else
      begin
        Result := Result + V[I + 1]; // \\ \" \/ 等：取后一个字符
        I := I + 2;
        Continue;
      end;
    end;
    Result := Result + V[I];
    I := I + 1;
  end;
end;

function ParseJsonStr(const S, Key: String): String;
// 提取 "key":"value" 的字符串值并解转义（data_root 中文路径用；exe 自报最可靠）
var
  P, Q: Integer;
  V: String;
begin
  Result := '';
  P := Pos('"' + Key + '"', S);
  if P = 0 then
    Exit;
  V := Copy(S, P + Length(Key) + 2, MaxInt);
  P := Pos(':', V);
  if P = 0 then
    Exit;
  V := Copy(V, P + 1, MaxInt);
  P := Pos('"', V);
  if P = 0 then
    Exit;
  V := Copy(V, P + 1, MaxInt);
  Q := Pos('"', V);
  if Q > 1 then
    Result := JsonUnescape(Copy(V, 1, Q - 1));
end;

function GetStatsLine(): String;
// 运行 vkb.exe --stats-json 取实数（表缺/失败回落 0——弹窗不因统计失败缺失）
// 输出文件放 {app} 旁而非 {tmp}——{tmp} 在卸载器环境不保证可用
var
  Tmp, S: String;
  SA: AnsiString;
  ResultCode, Videos, Pages: Integer;
begin
  Videos := 0;
  Pages := 0;
  Tmp := ExpandConstant('{app}\__vkb-stats.json');
  DeleteFile(Tmp);
  if FileExists(ExpandConstant('{app}\{#AppExe}')) then
  begin
    if Exec(ExpandConstant('{app}\{#AppExe}'), '--stats-json "' + Tmp + '"',
            '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      if LoadStringFromFile(Tmp, SA) then
      begin
        S := SA;
        Videos := ParseJsonInt(S, 'videos');
        Pages := ParseJsonInt(S, 'pages');
        StatsDataRoot := ParseJsonStr(S, 'data_root'); // exe 自报数据根（覆盖中文路径）
      end;
  end;
  DeleteFile(Tmp);
  Result := Format('%d 条视频、%d 篇知识页', [Videos, Pages]);
end;

// ---- 默认安装目录：E 盘存在 → E:\Programs\视频知识库（用户红线：默认盘=E 盘项目安装路径，
// 禁 C 盘）；无 E 盘机器给可写回退 %LOCALAPPDATA%\Programs
function GetDefaultDir(Param: String): String;
begin
  { B-09 修（20261124）：默认目录固定安装区——路径编译期固化，避开运行时
    /DIR 传参的中文编码坑（曾致「文件夹名称无效」四连败） }
  if DirExists('E:\claoud project\视频知识库安装路径\video-knowledge-base') then
    Result := 'E:\claoud project\视频知识库安装路径\video-knowledge-base'
  else if DirExists('E:') then
    Result := 'E:\Programs\{#AppName}'
  else
    Result := ExpandConstant('{localappdata}\Programs\{#AppName}');
end;

// ---- 改路径拦截提示（20261126 用户拍板「只做拦截提示」）----
// 根因：HasExistingLibrary() 看的是 {当前选中路径}\data\vkb.db——改了路径就判「全新安装」，
// 升级沿用/覆盖页整页跳过、PrepareToInstall 一个字节不动 → 旧库留在原地、新位置开空库
// （数据不丢但用户以为丢了；与 37 的 VT 装错目录同族）。路径页已强制显示（DisableDirPage=no），
// 改路径第一次变得可能，这里补最后一道人工闸门。

function GetPrevInstallDir(): String;
// 旧安装位置 = 卸载注册表 App Path（与 [Setup] AppId {7A5C9A1E-VKB-v17} 对应的 _is1 项）。
// 硬编码 key 有意为之：AppId 行绝不能动（改一个字符 Windows 即视为另一产品，卸载记录错乱）。
var
  S: String;
begin
  Result := '';
  if RegQueryStringValue(HKCU,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{7A5C9A1E-VKB-v17}_is1',
    'Inno Setup: App Path', S) then
    Result := Trim(S);
end;

function NormalizeDir(const D: String): String;
// 路径比较前归一：去尾反斜杠（>盘符根）——注册表值可能带尾 \、WizardDirValue 不带
var
  S: String;
begin
  S := Trim(D);
  while (Length(S) > 3) and (S[Length(S)] = '\') do
    Delete(S, Length(S), 1);
  Result := S;
end;

// ---- 功能一：升级覆盖询问（默认不勾=沿用；勾选=先问备份再换出厂内容）----

procedure InitializeWizard();
var
  Hint: TNewStaticText;
begin
  OverwritePage := CreateCustomPage(wpSelectComponents,
    '检测到已有数据库', '升级安装 · 库内容处理');
  OverwriteCheck := TNewCheckBox.Create(OverwritePage);
  OverwriteCheck.Parent := OverwritePage.Surface;
  OverwriteCheck.Top := 8;
  OverwriteCheck.Width := OverwritePage.SurfaceWidth;
  OverwriteCheck.Checked := False; // 默认安全原则：不勾=什么都不动
  OverwriteCheck.Caption := '覆盖当前版本的库内容（视频/知识页/身份证/key/embedding 全部换成新版出厂内容）';
  Hint := TNewStaticText.Create(OverwritePage);
  Hint.Parent := OverwritePage.Surface;
  Hint.Top := OverwriteCheck.Top + OverwriteCheck.Height + 12;
  Hint.Width := OverwritePage.SurfaceWidth;
  Hint.WordWrap := True;
  Hint.Caption := '不勾 ＝ 什么都不动：沿用之前的库和资料、key、embedding 等（推荐）。' + #13#10 +
                  '勾选 ＝ 旧库整套替换为新版出厂内容；替换前会询问「要不要先备份旧库」。';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if (OverwritePage <> nil) and (PageID = OverwritePage.ID) then
    Result := not HasExistingLibrary(); // 全新安装不弹此询问
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Prev, Cur: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    // 改路径闸门：旧库在旧位置、新位置空 → 提示「旧库不跟过去」（可继续/可返回改回）
    if WizardSilent() then
      Exit;
    Prev := GetPrevInstallDir();
    Cur := WizardDirValue;
    if (Prev <> '')
      and (not SameText(NormalizeDir(Prev), NormalizeDir(Cur)))
      and FileExists(Prev + '\data\vkb.db')
      and (not FileExists(Cur + '\data\vkb.db')) then
    begin
      if MsgBox(
        '注意：改到新位置后，旧库不会自动跟过来。' + #13#10#13#10 +
        '旧库位置：' + Prev + #13#10 +
        '新位置  ：' + Cur + #13#10#13#10 +
        '新位置将安装为全新空库；你的视频/知识页/身份证/key/embedding 仍留在旧位置（不会丢失）。' + #13#10#13#10 +
        '建议：点「取消」返回，装回原路径以直接沿用旧库。' + #13#10 +
        '确定要装到新位置：点「继续」，装完后需手动把旧位置的 data、uploads、exports、video 拷贝过来。',
        mbConfirmation, MB_OKCANCEL) = IDCANCEL then
        Result := False; // 留在路径页改回
    end;
    Exit;
  end;
  if CurPageID = wpSelectComponents then
  begin
    // v1.8.4：静默安装（//VERYSILENT）不弹确认框——本次矩阵安装实测踩坑
    // （组件勾选语义由命令行 //COMPONENTS 决定，无需人工确认）；
    // IsComponentSelected 已弃用 -> WizardIsComponentSelected（Inno 警告修复）
    if WizardSilent() then
      Exit;
    if not WizardIsComponentSelected('models_vector') and not WizardIsComponentSelected('models_asr') then
    begin
      if MsgBox('未勾选任何本地模型：检索将退为关键词档、转写不可用（可在设置补配云服务或模型）。' #13#10 '继续安装吗？', mbConfirmation, MB_YESNO) = IDNO then
        Result := False;
    end;
    Exit;
  end;
  if (OverwritePage <> nil) and (CurPageID = OverwritePage.ID) then
    OverwriteWanted := OverwriteCheck.Checked;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
// 安装真正开始前处理覆盖（此时向导不可回退，是唯一安全时点）。
// 旧库一律先移动到 backup\ 再安装——安装中止旧库仍在（拓展计划边缘场景④）。
var
  Stamp, Dest, Root, Err: String;
  ResultCode: Integer;
begin
  Result := '';

  // 边缘场景①（矩阵实测 20261120）：vkb.exe 运行中静默升级曾 exit 5 失败——
  // pywebview「退出确认」对话框拦住 CloseApplications 温和关闭。安装前主动终止
  // （行业惯例：Chrome/VSCode 更新均先关旧进程）。交互模式先提示；静默直接终止。
  if Exec('tasklist.exe', '/FI "IMAGENAME eq {#AppExe}" /NH', '', SW_HIDE,
          ewWaitUntilTerminated, ResultCode) then
  begin
    // tasklist 在无匹配时输出 INFO 行——用 findstr 精确判进程存在
    if Exec('cmd.exe', '/c tasklist /FI "IMAGENAME eq {#AppExe}" /NH | findstr /I "{#AppExe}" >nul',
            '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0) then
    begin
      if (not WizardSilent()) then
        if MsgBox('检测到视频知识库正在运行。安装需要先关闭它（未保存的操作不受影响，库数据不会丢失）。' + #13#10 +
                  '现在关闭并继续安装吗？', mbConfirmation, MB_YESNO) = IDNO then
        begin
          Result := '已取消安装——请手动关闭视频知识库后重新运行安装程序';
          Exit;
        end;
      Exec('taskkill.exe', '/F /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Sleep(1500); // 等进程句柄释放
    end;
  end;

  // 自动化参数（测试用）：/OVERWRITE=yes 强制覆盖；/BACKUP=yes | /NOBACKUP=yes 定备份
  if ExpandConstant('{param:Overwrite|}') <> '' then
    OverwriteWanted := True;
  if not OverwriteWanted then
    Exit;
  if not HasExistingLibrary() then
    Exit;

  // 备份询问（用户自选——grill 拍板「备份也交给用户选」）
  if ExpandConstant('{param:Backup|}') <> '' then
    BackupWanted := True
  else if ExpandConstant('{param:NoBackup|}') <> '' then
    BackupWanted := False
  else
  begin
    case MsgBox('覆盖前要不要先备份旧库？' + #13#10#13#10 +
                '是（Y）＝ 备份后再覆盖（旧库保存到 ' + ExpandConstant('{app}\backup') + '）' + #13#10 +
                '否（N）＝ 不备份直接覆盖（旧库不可恢复）' + #13#10 +
                '取消 ＝ 放弃本次安装（库内容保持原样）',
                mbConfirmation, MB_YESNOCANCEL) of
      IDYES: BackupWanted := True;
      IDNO: BackupWanted := False;
      IDCANCEL:
        begin
          Result := '已取消安装——库内容保持原样';
          Exit;
        end;
    end;
  end;

  Stamp := GetDateTimeString('yyyymmdd-hhnnss', '-', ':');
  if BackupWanted then
    Dest := ExpandConstant('{app}\backup\preupgrade-') + Stamp
  else
    Dest := ExpandConstant('{app}\backup\__staging-') + Stamp;
  ForceDirectories(Dest);
  // 边缘④ P3（20261120 实测）：StagingDir 先于移动赋值——失败回滚时 RollbackMoved
  // 才能清掉空壳 Dest（此前失败路径留下空 preupgrade 目录误导用户以为有备份）
  StagingDir := Dest;

  Root := DataRoot();
  Err := '';
  if not MoveDirSafe(Root + '\data', Dest + '\data', Err) then
  begin
    RollbackMoved();
    Result := Err;
    Exit;
  end;
  if not MoveDirSafe(Root + '\uploads', Dest + '\uploads', Err) then
  begin
    RollbackMoved();
    Result := Err;
    Exit;
  end;
  if not MoveDirSafe(Root + '\exports', Dest + '\exports', Err) then
  begin
    RollbackMoved();
    Result := Err;
    Exit;
  end;
  if not MoveDirSafe(ExpandConstant('{app}\video'), Dest + '\video', Err) then
  begin
    RollbackMoved();
    Result := Err;
    Exit;
  end;
  StagingDir := Dest;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    InstallOk := True;
  if CurStep = ssDone then
  begin
    if OverwriteWanted and (MovedCount > 0) then
    begin
      if InstallOk then
      begin
        // 安装成功：「不备份」的暂存旧库此刻才删——此前任何失败都可回滚
        if (not BackupWanted) and (StagingDir <> '') then
          DelTree(StagingDir, True, True, True);
      end
      else
        RollbackMoved();  // 安装失败/中止：旧库移回原位
    end;
  end;
end;

// ---- 功能二：卸载三选（保留数据 / 全部删除+实数二次确认 / 取消）----

function InitializeUninstall(): Boolean;
var
  Stats: String;
  ResultCode: Integer;
begin
  Result := True;
  PurgeAll := False;
  // BUG-007 修（20261126 实测）：卸载前先关运行中的程序——否则文件被占用删不掉，
  // 但静默模式 exit=0 + 快捷方式已删 = 假成功（Program Files 现场 134M 孤儿残留）。
  // 对齐安装侧 PrepareToInstall 边缘①（程序运行中先 taskkill 再动手）。
  Exec('taskkill.exe', '/F /IM vkb.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if ResultCode = 0 then
    Sleep(1500); // 杀到才等句柄释放；没这个进程也不用等
  // 自动化参数（测试用）：/KEEPDATA=yes | /PURGEALL=yes（配合 /VERYSILENT）
  if ExpandConstant('{param:PurgeAll|}') <> '' then
    PurgeAll := True
  else if ExpandConstant('{param:KeepData|}') <> '' then
    PurgeAll := False
  else if UninstallSilent() then
    Exit // BUG-006 修（20261126）：静默卸载无参=保留数据（安全默认）直接走，
         // 不弹三选（原版 MsgBox 无视 /VERYSILENT 挂起等人工，自动化卡死现场实录）
  else
  begin
    case MsgBox('卸载方式请选择：' + #13#10#13#10 +
                '是（Y）＝ 保留数据卸载：删除程序，保留身份证/知识库/视频/key/embedding' + #13#10 +
                '            （数据都在，重装后可继续给 AI 用）' + #13#10#13#10 +
                '否（N）＝ 全部删除：程序 + 全部数据 + 备份一并删除（不可恢复）' + #13#10#13#10 +
                '取消 ＝ 中止卸载（什么都不动）',
                mbConfirmation, MB_YESNOCANCEL) of
      IDYES: PurgeAll := False;
      IDNO: PurgeAll := True;
      IDCANCEL:
        begin
          Result := False; // 中止卸载
          Exit;
        end;
    end;
  end;

  // 「全部删除」二次确认：实数影响面（查库统计，不写死）
  if PurgeAll then
  begin
    Stats := GetStatsLine(); // 顺带取 exe 自报数据根（静默模式也要，供清理用）
    if (not UninstallSilent()) then
      if MsgBox('此操作不可恢复！' + #13#10#13#10 +
                '将永久删除：' + Stats + '、全部 key 与备份。' + #13#10#13#10 +
                '确认全部删除？', mbConfirmation, MB_YESNO) = IDNO then
        Result := False; // 不确认=中止卸载
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Guide: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  if PurgeAll then
  begin
    RemoveLibraryDirs(DataRoot());
    // 最后清 {app} 残余（unins000.exe 由卸载器自身收尾）
    DelTree(ExpandConstant('{app}'), False, True, True);
  end
  else
  begin
    // 保留数据卸载：目录留引导（拓展计划边缘场景⑤）
    Guide := '你的数据在这里（卸载时选择了「保留数据」）：' + #13#10#13#10 +
             '  身份证/知识页/key/embedding 索引：' + DataRoot() + '\data' + #13#10 +
             '  视频文件：' + ExpandConstant('{app}\video') + #13#10 +
             '  导出留档：' + DataRoot() + '\exports' + #13#10 +
             '  覆盖/升级备份：' + ExpandConstant('{app}\backup') + #13#10#13#10 +
             '重装视频知识库后，以上数据可继续给 AI 问答/检索使用。' + #13#10 +
             '如需彻底清理，手动删除上述目录即可。';
    SaveStringsToUTF8File(ExpandConstant('{app}\你的数据在这里.txt'), [Guide], True);
  end;
end;
