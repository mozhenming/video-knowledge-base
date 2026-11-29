<template>
      <!-- 0.6b：备份/换机导出 -->
      <el-card>
        <template #header><b>备份与换机</b><HelpDot text="把全部数据打包成 zip（可选带视频），换电脑时在新机器导入即可完整恢复；恢复后知识库向量会自动重建。" /></template>
        <el-form label-width="130px" class="settings-form">
          <el-form-item label="导出数据包">
            <el-checkbox v-model="backupIncludeVideos">包含视频文件（体积大，按需勾选）</el-checkbox>
            <div>
              <el-button type="primary" :loading="backupLoading" @click="exportBackup" style="margin-top:6px">
                导出 zip 数据包
              </el-button>
            </div>
            <div class="tip">包含视频身份证/字幕/设置与<b>加密密钥</b>（换机后数据可解）——请妥善保管，勿外传。导出后自动下载到本地</div>
          </el-form-item>
          <el-form-item label="导入数据包">
            <el-upload :auto-upload="false" :limit="1" accept=".zip"
              :on-change="onBackupFile" :show-file-list="true">
              <el-button>选择备份 zip…</el-button>
            </el-upload>
            <el-button type="success" :loading="restoring" :disabled="!backupFile"
              @click="importBackup" style="margin-top:6px">导入并重启生效</el-button>
            <div class="tip">导入后<b>重启服务</b>自动完成恢复并重建知识向量索引（换机后 embedding 配置可能不同，统一重做）</div>
          </el-form-item>
          <el-form-item label="AI 可读导出">
            <el-button :loading="aiExporting" @click="exportAiReadable">导出 llms.txt + JSON-LD</el-button>
            <div class="tip">2.10：知识库导出 agent 可直接读的双格式包（llms.txt 摘要索引 + knowledge.jsonld 结构化 + 每条身份证 .txt/.json 姊妹文件）——可整包贴给任一 LLM/agent 使用</div>
          </el-form-item>
          <!-- 2.1 知识图谱轻展示 -->
          <el-form-item label="知识图谱">
            <template v-if="kgStat.available">
              <el-tag size="small" type="success">实体 {{ kgStat.nodes }} 个 · 关系 {{ kgStat.edges }} 条</el-tag>
              <div class="tip" style="width:100%">
                高连接实体：{{ (kgStat.top_entities || []).slice(0, 8).map(e => e.name).join('、') || '暂无' }}
              </div>
            </template>
            <el-tag v-else size="small" type="info">未建立（入知识库的视频自动增量入图）</el-tag>
            <el-button size="small" style="margin-left:8px" @click="loadKg">刷新</el-button>
            <div class="tip" style="width:100%">2.1：图谱+向量双通道检索（问答自动关联跨视频内容）；删除/标垃圾自动清实体</div>
          </el-form-item>
        </el-form>
      </el-card>

      <!-- 4.5 检查更新 -->
      <el-card style="margin-top:16px">
        <template #header><b>版本与更新（4.5）</b><HelpDot text="查看当前版本号、检查有没有新版；有新版时提示下载新安装包覆盖安装（数据保留）。" /></template>
        <el-form label-width="130px" class="settings-form">
          <el-form-item label="当前版本">
            <el-tag size="small">v{{ appVersion }}</el-tag>
            <el-button size="small" style="margin-left:10px" :loading="checkingUpdate"
              @click="checkUpdate">检查更新</el-button>
            <div class="tip" style="width:100%">{{ updateHint || '离线不报错；有新版时提示下载新 Setup 覆盖安装（数据保留）' }}</div>
          </el-form-item>
        </el-form>
      </el-card>

      <!-- 清理工具（建议5：清理归「数据与备份」组） -->
      <el-card style="margin-top:16px">
        <template #header><b>清理工具</b><HelpDot text="一键清掉可再生的缓存数据或演示资料，释放空间；不影响真实视频与知识库。" /></template>
        <el-form label-width="130px" class="settings-form">
          <el-form-item label="清理缓存">
            <el-button type="warning" :loading="clearingCache" @click="clearCache">清理缓存</el-button>
            <div class="tip">缓存是 yt-dlp 元数据/分词等可再生数据（删了自动重建）——不影响任何用户数据/模型/密钥</div>
          </el-form-item>
          <!-- v4 条3：一键清除演示资料 -->
          <el-form-item label="演示资料">
            <el-button type="danger" plain @click="clearDemo">一键清除演示资料</el-button>
            <div class="tip">删除全部演示视频/项目（带「演示」角标的），不影响你的真实资料</div>
          </el-form-item>
        </el-form>
      </el-card>
</template>

<script setup lang="ts">
/** SettingsDataTab：设置页「数据与备份」tab（自 SettingsView.vue 拆分——模板原文逐字搬入零改动，
 *  标识符从 useSettingsState() 单例解构平铺，保证模板裸标识符在 setup 作用域可见）。 */
import HelpDot from '../../components/HelpDot.vue'
import { useSettingsState } from './useSettings'

const state = useSettingsState() as Record<string, any>
const {
  aiExporting, appVersion, backupFile, backupIncludeVideos,
  backupLoading, checkUpdate, checkingUpdate, clearCache,
  clearDemo, clearingCache, exportAiReadable, exportBackup,
  importBackup, kgStat, loadKg, onBackupFile,
  restoring, updateHint
} = state as any
</script>

<style scoped>
/* label 加宽让「max_tokens（推荐 2048）」完整展示（图2 截断修复） */
.settings-form :deep(.el-form-item__label) { width: 180px; }
.settings-form { max-width: 760px; }
/* .tip 已收编至 ep-override.css 全局 */
</style>
