<template>
      <!-- 0.3：Cookie 过期红标 -->
      <el-alert v-if="cookieExpired.length" type="error" show-icon :closable="false" style="margin-bottom:16px"
        :title="`${cookieExpired.join('、')}登录态已过期/无效——请在下方重新获取登录态`" />

      <!-- 密码设置从顶部挪进「账户与安全」组（建议5） -->
      <el-card>
        <template #header><b>修改登录密码</b><HelpDot text="改登录密码。改完立即生效，旧密码作废；忘记旧密码可在登录页用密保问题重置。" /></template>
        <el-form label-width="130px" class="settings-form">
          <el-form-item label="旧密码"><el-input v-model="pwd.old" type="password" show-password /></el-form-item>
          <el-form-item label="新密码"><el-input v-model="pwd.new" type="password" show-password placeholder="至少 6 位" /></el-form-item>
          <el-form-item><el-button type="primary" @click="changePwd">修改密码</el-button></el-form-item>
        </el-form>
      </el-card>

      <!-- 建议4：免密登录 + 密保找回 -->
      <el-card style="margin-top:16px">
        <template #header><b>登录方式（私人设备便利）</b><HelpDot text="免密登录适合私人电脑；密保问题用于忘记密码时在登录页找回。共享电脑请保持免密关闭。" /></template>
        <el-form label-width="130px" class="settings-form">
          <el-form-item label="免密登录">
            <el-switch v-model="autoLogin" active-text="开" inactive-text="关" @change="saveAutoLogin" />
            <div class="tip">开启后启动服务即自动进入主界面（免输密码）。<b>仅建议私人电脑开启</b>；共享电脑请保持关闭</div>
          </el-form-item>
          <el-form-item label="密保问题">
            <el-select v-model="securityQuestion" placeholder="选择密保问题（用于忘记密码找回）" style="width:320px"
              filterable allow-create>
              <el-option label="我的出生城市是？" value="我的出生城市是？" />
              <el-option label="我的第一所学校是？" value="我的第一所学校是？" />
              <el-option label="我的宠物名字是？" value="我的宠物名字是？" />
              <el-option label="我最喜欢的一本书是？" value="我最喜欢的一本书是？" />
            </el-select>
          </el-form-item>
          <el-form-item label="密保答案">
            <el-input v-model="securityAnswer" placeholder="登录页「忘记密码」时验证用（不区分大小写）" clearable />
            <div class="tip">忘记密码时回答此问题即可重置；答案加密存储于本机</div>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" @click="saveSecurity">保存登录方式设置</el-button>
          </el-form-item>
        </el-form>
      </el-card>

      <el-card style="margin-top:16px">
        <template #header><b>抖音登录态（扫码 / Cookie 两种方式）</b><HelpDot text="采集抖音要先登录。推荐扫码（登录态与采集共用，重启免重登）；扫码不便时切「Cookie 登录」有四种取 Cookie 的办法。" /></template>
        <!-- D2：扫码与 Cookie 两种方式并存、可切换（Cookie 通道为旧版四形态恢复） -->
        <el-radio-group v-model="douyinLoginMode" style="margin-bottom:12px">
          <el-radio-button value="qr">扫码登录（推荐）</el-radio-button>
          <el-radio-button value="cookie">Cookie 登录</el-radio-button>
        </el-radio-group>
        <div>
          <el-button @click="$router.push('/wizard')">去向导配置</el-button>
          <el-button type="danger" plain @click="clearDouyinLogin">清空登录态</el-button>
        </div>
        <div class="tip" style="margin-top:8px">
          扫码登录与采集共用同一浏览器身份（登录态持久保存，重启免重登）。
          Cookie 加密存储、脱敏显示；删除后历史数据保留。
        </div>

        <!-- 形态一：扫码登录（v1.5） -->
        <template v-if="douyinLoginMode === 'qr'">
          <div style="margin-top:10px">
            <el-button type="primary" :loading="qrStarting" @click="startDouyinQr">开始扫码登录</el-button>
            <el-button @click="cancelQr" v-if="qrState === 'waiting_scan' || qrState === 'opening'">
              取消登录
            </el-button>
          </div>
          <div v-if="qrMsg" :style="{ marginTop: '8px', color: qrState === 'logged_in' ? 'var(--vkb-ok)' : 'var(--vkb-warn)' }">
            {{ qrMsg }}
            <el-button v-if="qrState === 'logged_in'" size="small" type="success"
                       style="margin-left:8px" @click="commitDouyinQr">保存登录态</el-button>
          </div>
        </template>

        <!-- 形态二：Cookie 登录（D2 恢复旧版四通道：自动读取/旧版直读/一键脚本/智能粘贴） -->
        <template v-else>
          <el-form label-width="110px" class="settings-form" style="margin-top:10px">
            <el-form-item label="自动读取">
              <el-button type="primary" :loading="cookieLoading" @click="cdpCookie">
                <AppIcon name="Monitor" :size="16" class="btn-ic" /><span>自动读取（推荐·接管浏览器）</span>
              </el-button>
              <el-button :loading="cookieLoading" @click="autoCookie">旧版直读</el-button>
              <div class="tip">自动读取会弹出浏览器窗口；要求该浏览器登录过抖音网页版。失败请用下方一键脚本</div>
            </el-form-item>
            <el-form-item label="一键脚本">
              <el-button @click="copyCookieScript"><AppIcon name="Clipboard" :size="16" class="btn-ic" /><span>复制一键脚本</span></el-button>
              <div class="tip">在抖音网页版按 F12 → 控制台/Console → 粘贴回车，Cookie 自动进剪贴板，再点下方「保存并校验」即可</div>
            </el-form-item>
            <el-form-item label="智能粘贴（推荐）">
              <el-input v-model="manualCookie" type="textarea" :rows="4"
                placeholder="在 F12 → Network 里随便点开一个请求，把 Request Headers 整段复制粘到这里即可（不用自己找 Cookie 行，系统自动识别）" />
              <div style="margin-top:8px;display:flex;gap:8px">
                <el-button :loading="parsing" @click="parseCookie"><AppIcon name="Search" :size="16" class="btn-ic" /><span>智能识别 Cookie</span></el-button>
                <el-button type="primary" :loading="cookieLoading" @click="saveManualCookie()">保存并校验</el-button>
                <!-- 凭证齐全但被风控拦时的出口 -->
                <el-button v-if="forceAvailable" type="warning" plain :loading="cookieLoading"
                  @click="saveManualCookie(true)">强制保存（跳过校验）</el-button>
              </div>
              <!-- 识别结果可视化——登录凭证键高亮，一眼确认对不对 -->
              <div v-if="parsed" class="parse-result">
                <el-alert :type="parsed.ok ? 'success' : 'warning'" :closable="false" :title="parsed.message" />
                <div v-if="parsed.keys?.length" class="key-list">
                  <el-tag v-for="k in parsed.keys" :key="k.name" :type="k.is_auth ? 'danger' : 'info'"
                    class="key-tag" effect="plain">
                    {{ k.name }}={{ String(k.value || '').slice(0, 4) }}…  <!-- P3 修：凭证值只显前4位 -->
                  </el-tag>
                  <div class="tip">红色 tag = 登录凭证关键键（sessionid 等）</div>
                </div>
              </div>
            </el-form-item>
          </el-form>
        </template>
      </el-card>

      <el-card style="margin-top:16px">
        <template #header><b>B站登录态（扫码 / Cookie 两种方式）</b><HelpDot text="B站收藏夹采集要先登录。用 B站 App 扫二维码即可（手机上确认一下）；也可以自动读取浏览器里已登录的 B站状态。" /></template>
        <!-- D2：扫码与 Cookie 两种方式并存、可切换 -->
        <el-radio-group v-model="biliLoginMode" style="margin-bottom:12px">
          <el-radio-button value="qr">扫码登录（推荐）</el-radio-button>
          <el-radio-button value="cookie">Cookie 登录</el-radio-button>
        </el-radio-group>
        <!-- 报告#7：与抖音卡同构的按钮组（此前无清空登录态/去向导入口）；间距包裹层修复按钮黏连（台账⑤） -->
        <div style="margin-top:10px">
          <el-button @click="$router.push('/wizard')">去向导配置</el-button>
          <el-button type="danger" plain @click="clearBiliLogin">清空登录态</el-button>
        </div>
        <div class="tip" style="margin-top:8px">
          二维码 3 分钟内有效；Cookie 加密存储、脱敏显示；清空后历史数据保留。
        </div>

        <!-- 形态一：扫码登录（v1.5） -->
        <template v-if="biliLoginMode === 'qr'">
          <div style="margin-top:10px">
            <el-button type="primary" :loading="biliQrLoading" @click="startBiliQr">生成二维码</el-button>
            <el-button v-if="biliQrKey" @click="cancelBiliQr">取消</el-button>
          </div>
          <div v-if="biliQrKey" style="margin-top:10px">
            <div style="font-size:13px;color:var(--vkb-text-3)">
              状态：{{ biliQrMsg || '等待扫码…' }}（约 3 分钟内有效）
            </div>
            <div style="margin-top:8px;padding:12px;background:var(--vkb-bg-page);border:1px solid var(--vkb-line);border-radius:8px">
              <div style="font-size:13px;margin-bottom:8px;text-align:center">请用哔哩哔哩 App 扫描下方二维码登录</div>
              <img v-if="biliQrDataUrl" :src="biliQrDataUrl" alt="B站登录二维码"
                   style="width:180px;height:180px;display:block;margin:0 auto;background:var(--vkb-surface);padding:8px;border-radius:8px">
              <div v-else style="font-size:12px;color:var(--vkb-text-4);text-align:center;padding:24px 0">{{ biliQrFailed ? '二维码渲染失败——请用下方链接登录' : '二维码生成中…' }}</div>
              <div style="margin-top:8px;font-size:12px;color:var(--vkb-text-3);word-break:break-all;text-align:center">
                扫不了？浏览器打开此链接同样可登录：<a :href="biliQrUrl" target="_blank" rel="noopener">{{ biliQrUrl }}</a>
              </div>
            </div>
          </div>
        </template>

        <!-- 形态二：Cookie 登录（D2 恢复：自动读取浏览器 / 手动粘贴） -->
        <template v-else>
          <el-form label-width="110px" class="settings-form" style="margin-top:10px">
            <el-form-item label="自动读取">
              <el-button type="primary" :loading="biliCookieLoading" @click="saveBiliCookieAuto">
                读取浏览器 B站登录态
              </el-button>
              <div class="tip">从本机 Edge/Chrome 读取已登录的 B站 Cookie（要求浏览器登录过 www.bilibili.com）</div>
            </el-form-item>
            <el-form-item label="手动粘贴">
              <el-input v-model="biliManualCookie" type="textarea" :rows="3"
                placeholder="粘贴 B站 Cookie（含 SESSDATA=... 的整段；F12 → Network 任意请求的 Request Headers 里复制）" />
              <div style="margin-top:8px">
                <el-button type="primary" :loading="biliCookieLoading" @click="saveBiliCookieManual">保存并校验</el-button>
              </div>
            </el-form-item>
          </el-form>
        </template>
      </el-card>
</template>

<script setup lang="ts">
/** SettingsAccountTab：设置页「账户与安全」tab（自 SettingsView.vue 拆分——模板原文逐字搬入零改动，
 *  标识符从 useSettingsState() 单例解构平铺，保证模板裸标识符在 setup 作用域可见）。 */
import HelpDot from '../../components/HelpDot.vue'
import AppIcon from '../../components/AppIcon.vue'
import { useSettingsState } from './useSettings'

const state = useSettingsState() as Record<string, any>
const {
  autoCookie, autoLogin, biliCookieLoading, biliLoginMode,
  biliManualCookie, biliQrDataUrl, biliQrFailed, biliQrKey,
  biliQrLoading, biliQrMsg, biliQrUrl, cancelBiliQr,
  cancelQr, cdpCookie, changePwd, clearBiliLogin,
  clearDouyinLogin, commitDouyinQr, cookieExpired, cookieLoading,
  copyCookieScript, douyinLoginMode, forceAvailable, manualCookie,
  parseCookie, parsed, parsing, pwd,
  qrMsg, qrStarting, qrState, saveAutoLogin,
  saveBiliCookieAuto, saveBiliCookieManual, saveManualCookie, saveSecurity,
  securityAnswer, securityQuestion, startBiliQr, startDouyinQr
} = state as any
</script>

<style scoped>
/* label 加宽让「max_tokens（推荐 2048）」完整展示（图2 截断修复） */
.settings-form :deep(.el-form-item__label) { width: 180px; }
.settings-form { max-width: 760px; }
/* .tip 已收编至 ep-override.css 全局 */
/* Cookie 智能识别结果（D2 恢复旧版四通道，样式同向导） */
.parse-result { margin-top: 10px; width: 100%; }
.key-list { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }
.key-tag { font-family: Consolas, monospace; }
</style>
