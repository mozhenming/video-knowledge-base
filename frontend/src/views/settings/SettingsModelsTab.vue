<template>
      <el-card>
        <template #header><b>对话模型（LLM）</b><HelpDot text="整个软件的 AI 大脑：选好模板、填上 API Key，AI 自动填写、问答、打分就全都能用了。" /></template>
        <el-alert type="info" :closable="false" style="margin-bottom:14px"
          title="填好这三项并点「保存并测试」，AI 摘要、问答、智能打分即可全部使用。支持豆包 Ark / DeepSeek / Kimi / 通义 / Ollama 等 OpenAI 兼容接口" />

        <!-- 多套模型配置下拉切换（bug5 需求） -->
        <el-form label-width="170px" class="settings-form">
          <el-form-item>
            <template #label>参数模板 <HelpDot text="选一套模板自动填好推荐参数（如 DeepSeek、Kimi、本地 Ollama），也可以把当前配置存成自己的模板下次一键套用。" /></template>
            <el-select v-model="tplName" placeholder="选模板自动填入推荐参数（内置+自定义）" style="width:240px"
              @change="applyTemplate">
              <el-option-group label="内置">
                <el-option v-for="t in builtinTemplates" :key="t.name" :label="`${t.name}（${t.model}）`" :value="t.name" />
              </el-option-group>
              <el-option-group v-if="customTemplates.length" label="我的模板">
                <el-option v-for="t in customTemplates" :key="t.name" :label="`${t.name}（${t.model}）`" :value="t.name" />
              </el-option-group>
            </el-select>
            <el-button size="small" @click="saveTemplate">存为模板</el-button>
            <el-button v-if="tplName && isCustomTpl(tplName)" size="small" type="danger" plain @click="deleteTemplate(tplName)">删除</el-button>
            <HelpDot text="套用模板会自动填好兼容开关与推荐参数；「存为模板」把当前 Base URL/模型/参数保存为自定义模板，支持任意 OpenAI 兼容接口，下次一键套用。" />
            <div class="tip">选模板自动填推荐参数；当前配置可存为自己的模板</div>
          </el-form-item>
          <el-form-item>
            <template #label>模型配置 <HelpDot text="可保存多套 AI 服务配置（如 DeepSeek、本地 Ollama），随时下拉切换，切换即生效，不用重复填参数。" /></template>
            <el-select v-model="activeProfile" placeholder="选择已保存的配置" style="width:240px"
              @change="switchProfile">
              <el-option v-for="p in profiles" :key="p.name" :label="p.name" :value="p.name" />
            </el-select>
            <el-button style="margin-left:8px" type="primary" plain @click="saveAsProfile">保存为新配置</el-button>
            <el-popconfirm title="删除当前配置？" @confirm="deleteProfile">
              <template #reference><el-button type="danger" plain>删除配置</el-button></template>
            </el-popconfirm>
            <div class="tip">可保存多套（如 DeepSeek / 本地 Ollama），随时下拉切换，切换即生效</div>
          </el-form-item>
          <el-form-item label="Base URL">
            <el-input v-model="s.llm_base_url" placeholder="https://api.deepseek.com/v1" clearable />
            <div class="tip">DeepSeek：https://api.deepseek.com/v1 ｜ 豆包 Ark：https://ark.cn-beijing.volces.com/api/v3 ｜ 本地 Ollama：http://127.0.0.1:11434/v1</div>
          </el-form-item>
          <el-form-item label="API Key">
            <el-input v-model="s.llm_api_key" type="password" show-password placeholder="加密存储于本机，脱敏显示" clearable />
            <div class="tip">服务商后台创建的密钥；本地 Ollama 可留空</div>
          </el-form-item>
          <el-form-item label="模型名">
            <el-input v-model="s.llm_model" placeholder="deepseek-chat / mimo-v2.6-flash 等" clearable />
            <div class="tip">与服务商「模型名」完全一致（区分大小写）</div>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="testing" @click="test('llm')">保存并测试连接</el-button>
            <!-- 结果单条显示（bug2 同款处理） -->
            <el-tag v-if="testResult" :type="testResult.ok ? 'success' : 'danger'" style="margin-left:10px">
              {{ testResult.message }}
            </el-tag>
            <!-- BUG-1（20261129 拍板）：模块级保存（不带测试的快速保存） -->
            <el-button :loading="savingLlmBlock" style="margin-left:10px" @click="saveLlmBlock">保存（只保存本区块）</el-button>
          </el-form-item>
        </el-form>
      </el-card>

      <el-card>
        <template #header><b>生成参数</b><HelpDot text="控制 AI 回答的风格与长度；深度思考让复杂问题回答更严谨（更慢更耗 token）。不确定就保持推荐值。" /></template>
        <el-form label-width="170px" class="settings-form">
          <el-divider content-position="left"><b>对话质量</b><span class="grp-note">基础设置连通后再调</span></el-divider>

          <!-- bug4 修复：温度与 max_tokens 拆开独立表单项，不再挤压换行 -->
          <el-form-item>
            <template #label>温度（推荐 0.3）</template>
            <el-input-number v-model="tempNum" :min="0" :max="2" :step="0.1" style="width:160px" />
            <div class="tip">越低回答越稳定（0.1~0.5 适合问答/摘要）；想让文风灵活可到 0.7</div>
          </el-form-item>
          <el-form-item>
            <template #label>max_tokens（推荐 2048）</template>
            <el-input-number v-model="maxTokNum" :min="256" :max="32768" :step="256" style="width:160px" />
            <div class="tip">单次回答长度上限；知识页编译等长输出建议 4096 以上</div>
          </el-form-item>

          <el-divider content-position="left"><b>深度思考</b><span class="grp-note">需要时开启：更严谨但更慢更耗 token</span></el-divider>
          <el-form-item>
            <template #label>知识库问答·深度思考</template>
            <el-switch v-model="deepThinkQa" active-text="开" inactive-text="关" />
            <div class="tip">开启后问答会先逐步推理再作答；简单问题建议关闭（回答更快）</div>
          </el-form-item>
          <el-form-item>
            <template #label>智能搜索·深度思考</template>
            <el-switch v-model="deepThinkSearch" active-text="开" inactive-text="关" />
            <div class="tip">开启后搜索打分/意图理解更深入；大批量粗筛阶段不受影响（仍走规则零成本）</div>
          </el-form-item>
          <!-- BUG-1（20261129 拍板）：生成参数区块模块级保存（此前只能翻到页底全局保存） -->
          <el-form-item>
            <el-button type="primary" :loading="savingParamsBlock" @click="saveParamsBlock">保存（只保存本区块）</el-button>
            <el-button @click="restoreDefaults">恢复推荐默认值（本页表单）</el-button>
            <div class="tip">只保存上方生成参数（温度/max_tokens/深度思考/打分权重）；页底「保存设置」是全局保存</div>
          </el-form-item>
        </el-form>
      </el-card>

      <el-card>
        <template #header><b>语音转写（ASR）</b><HelpDot text="文案来源三级：官方字幕（零成本最准）→ 转写引擎 → AI 总结兜底。转写引擎顺序在下方四档里调（默认云优先：云失败自动回本地，全程无需手动管）。云 ASR 按量计费、音频出域；本地模型不出本机。" /></template>
        <el-form label-width="170px" class="settings-form">
          <!-- T106.9（O5）：跨 tab 提示——防用户漏找功能（实测口令曾两度跨 tab 定位失败） -->
          <div class="tip" style="width:100%;margin-bottom:6px">
            其他设置分在各 tab：<b>扫码登录/修改密码→「账户与安全」</b>；<b>零摩擦口令/路径存储→「高级」</b>；
            <b>回答模板微调→「Prompt 模板」</b>；<b>备份导出/清理→「数据与备份」</b>。
          </div>
          <!-- v1.7.1：转写方式四档（asr_engine_chain）——哪个优先+失败降级顺序用户可调；
               官方字幕永远在转写之前（采集层口径，零成本且最准） -->
          <el-form-item label="转写方式">
            <el-radio-group v-model="asrChain" @change="onAsrChainChange">
              <el-radio value="cloud_first">云优先（失败回本地）</el-radio>
              <el-radio value="local_first">本地优先（失败回云）</el-radio>
              <el-radio value="cloud_only">仅云 ASR</el-radio>
              <el-radio value="local_only">仅本地模型</el-radio>
            </el-radio-group>
            <div class="tip" style="width:100%">
              <template v-if="asrChain === 'cloud_first'">文案先取官方字幕（零成本最准）；无字幕时音频发云 ASR（快且稳），云失败自动回本地模型。需先在下方配置云 Key。</template>
              <template v-else-if="asrChain === 'local_first'">本地模型先跑（不出本机），失败回云兜底。适合想省云费、偶尔接受慢转写的用法。</template>
              <template v-else-if="asrChain === 'cloud_only'">只用云 ASR——云不可用时不转写（只入库不生成文案）。需已配置云 Key。</template>
              <template v-else>只用本地模型——音频绝不出本机（强承诺）。在下方「本地模型管理」选 faster-whisper 规格会自动联动（两处配置一处口径）。</template>
            </div>
          </el-form-item>
          <el-form-item label="当前应用">
            <!-- 条4/条8：本地/云双模型分色显示+按转写方式标注先后；UI 重排：tag 组 flex-wrap 不挤行 -->
            <div class="app-tags">
              <template v-if="asrState.asr_mode === 'off'">
                <el-tag type="info" size="small">不转写（未检测到本地模型和云 ASR）</el-tag>
              </template>
              <template v-else>
                <el-tag v-if="asrState.local_model" :type="chainPutsLocalFirst ? 'success' : 'info'" size="small">
                  本地：{{ asrState.local_model }}{{ chainPutsLocalFirst ? '（先用）' : '（后备）' }}
                </el-tag>
                <el-tag v-if="asrState.cloud_key_set" :type="chainPutsLocalFirst ? 'info' : 'primary'" size="small">
                  云：{{ asrState.cloud_model }}{{ chainPutsLocalFirst ? '（后备）' : '（先用）' }}
                </el-tag>
                <el-tag v-else type="info" size="small">云：未配置</el-tag>
                <el-tag type="primary" size="small" effect="plain">顺序：{{ asrState.chain_label }}</el-tag>
              </template>
            </div>
          </el-form-item>
          <el-form-item v-if="asrChain !== 'cloud_only'" label="默认本地模型(SenseVoice)">
            <el-tag v-if="asrState.ready?.sensevoice" type="success" size="small">已安装</el-tag>
            <el-tag v-else-if="asrDownloading" type="warning" size="small">下载中…</el-tag>
            <el-tag v-else type="info" size="small">未安装</el-tag>
            <el-button v-if="!asrState.ready?.sensevoice" size="small" type="primary"
              :loading="asrDownloading" style="margin-left:8px" @click="downloadAsrModel">
              下载模型包（约 254MB，CPU 可跑）
            </el-button>
            <el-button size="small" style="margin-left:8px" :loading="testingLocal" @click="testLocal">
              本地就绪检查
            </el-button>
            <!-- bug#1 转写进度（前端）：下载进度条 + 已下载/总量 + 下载来源；接口未就绪自动隐藏 -->
            <div v-if="asrDl.visible" style="width:100%;margin-top:8px">
              <!-- 04E·A 等宽分段：20 段等分表达字节进度（样张观感 + 百分比旁挂不丢精度） -->
              <div class="dl-seg-row">
                <SegmentProgress :total="20" :done="dlSegDone" style="flex:1" />
                <span class="dl-pct">{{ asrDlPercent }}%</span>
              </div>
              <div class="tip">
                {{ asrDlText }}<template v-if="asrDl.source"> · 下载来源：{{ asrDl.source }}</template>
              </div>
            </div>
            <div v-if="asrDl.status === 'error'" class="tip" style="width:100%;color:var(--vkb-bad)">
              下载失败：{{ asrDl.err || '请检查网络后重试' }}
            </div>
            <div v-if="testLocalMsg" class="tip" style="width:100%">{{ testLocalMsg }}</div>
            <div class="tip" style="width:100%">下载到 models/sensevoice/；安装后中文转写准确率显著高于 Whisper。想换其他本地引擎：在下方「本地模型管理」选 faster-whisper 规格会自动联动。</div>
          </el-form-item>
          <el-form-item v-if="asrChain !== 'local_only'" label="云 ASR 配置">
            <!-- v1.7.0 J1：多厂商模板+一句话定位（防小白无所适从） -->
            <el-select v-model="asrCloudTpl" placeholder="选择厂商模板（自动填地址与模型）" style="width:280px"
              @change="applyAsrTpl">
              <el-option v-for="t in asrTemplates" :key="t.name"
                :label="t.name" :value="t.name">
                <span>{{ t.name }}</span>
                <span class="tip" style="margin-left:8px;font-size:12px">{{ t.hint }}</span>
              </el-option>
              <!-- B-23：自定义选项——任意 OpenAI 兼容/自建服务手填三要素 -->
              <el-option label="自定义（手填地址/Key/模型名）" value="__custom__" />
            </el-select>
            <div class="tip" style="width:100%">模板只是自动填参数——下方的 API 地址 / Key / 模型名都可自己改，改完点「另存为配置」即可保存为自定义模板随时切换。</div>
            <div v-if="asrTplHint" class="tip" style="width:100%">{{ asrTplHint }}</div>
            <!-- 条3：阿里云走 dashscope 专用协议无需 URL——明示原因（此前 URL 框静默消失让人困惑） -->
            <template v-if="asrCloud.provider === 'aliyun'">
              <HelpDot text="阿里云走 dashscope 专用协议直连（国内可访问、按量计费），无需填写 API 地址；想用硅基流动/Groq/OpenAI 等标准接口请切换上方厂商模板。" />
              <div class="tip" style="width:100%;margin-top:6px">阿里云专用协议直连，无需填 API 地址</div>
            </template>
            <el-input v-else v-model="asrCloud.base_url"
              placeholder="API 地址（如 https://api.siliconflow.cn/v1）" style="width:320px;margin-top:6px" />
            <el-input v-model="asrCloud.api_key" placeholder="API Key（留空保留已存）" show-password
              style="width:280px;margin-top:6px" />
            <el-input v-model="asrCloud.model" placeholder="模型名（选模板自动填）"
              style="width:200px;margin-top:6px;margin-left:8px" />
            <el-button size="small" type="primary" style="margin-top:6px;margin-left:8px"
              @click="saveAsrCloud(true)">保存云配置</el-button>
            <el-button size="small" style="margin-top:6px" :loading="testingCloud" @click="testCloud">
              测试连接（真转写 1 秒音频）
            </el-button>
            <div v-if="testCloudMsg" class="tip" style="width:100%">{{ testCloudMsg }}</div>
            <div class="tip" style="width:100%">音频将发送到你选择的云服务商处理；本地模型（SenseVoice）不出本机。首次保存会弹出隐私告知确认框。</div>
          </el-form-item>
          <!-- 条5：云 ASR 多配置库（快切版）——多套保存+单配置生效+快速切换 -->
          <el-form-item v-if="asrChain !== 'local_only'" label="云 ASR 配置库">
            <div style="width:100%">
              <div v-for="p in asrProfiles" :key="p.name" class="profile-row">
                <el-tag v-if="p.name === asrProfilesActive" type="success" size="small">生效中</el-tag>
                <b style="margin-left:6px">{{ p.name }}</b>
                <span class="tip" style="margin-left:6px">
                  {{ p.provider === 'aliyun' ? '阿里云' : 'OpenAI 兼容' }} · {{ p.model || '未填模型' }} ·
                  {{ p.has_key ? p.api_key_masked : '无 Key' }}
                </span>
                <el-button size="small" style="margin-left:8px" :disabled="p.name === asrProfilesActive"
                  @click="activateAsrProfile(p.name)">设为生效</el-button>
                <!-- O1：候选配置切之前就能验证 key 好坏（真转写 1 秒音频） -->
                <el-button size="small" :loading="profileTesting === p.name" @click="testAsrProfile(p.name)">测试连接</el-button>
                <el-button size="small" type="danger" plain @click="deleteAsrProfile(p.name)">删除</el-button>
                <div v-if="profileTestMsg[p.name]" class="tip" style="width:100%;margin-left:6px"
                  :style="{ color: profileTestOk[p.name] ? 'var(--vkb-ok)' : 'var(--vkb-bad)' }">
                  {{ profileTestMsg[p.name] }}
                </div>
              </div>
              <div v-if="!asrProfiles.length" class="tip">
                还没有保存的配置——填好上方表单后取个名字点「另存为配置」，即可保存多套（不同厂商/不同 Key）随时一键切换。
              </div>
              <div style="margin-top:6px">
                <el-input v-model="newProfileName" placeholder="配置名（如：硅基流动免费档）" size="small"
                  style="width:240px" />
                <el-button size="small" type="primary" plain style="margin-left:6px" @click="saveAsrProfile">
                  另存为配置
                </el-button>
              </div>
            </div>
          </el-form-item>
          <!-- BUG-1（20261129 拍板）：ASR 区块模块级保存（云配置有自己的保存按钮，此处存转写四档） -->
          <el-form-item>
            <el-button type="primary" :loading="savingAsrBlock" @click="saveAsrBlock">保存（只保存本区块）</el-button>
            <div class="tip">保存转写方式四档；云 ASR 配置请用上方「保存云配置」（自动生效并引导取名）</div>
          </el-form-item>
        </el-form>
      </el-card>

      <!-- BUG-4（20261129 拍板）：Embedding 移到 ASR 之后（转写在前文案在后） -->
      <el-card>
        <template #header><b>Embedding（向量化）</b><HelpDot text="把文字变成向量供检索用（找料）。推荐云优先档配独立 Embedding 服务（如硅基 bge-m3）；本地模型在「本地模型管理」卡选择。" />
          <!-- 修复（20261118）：三枚互斥徽标加 disable-transitions——el-tag 内置 zoom
               过渡在 embTarget 快速翻转（初始 none→local）时会留下上一分支的幽灵节点，
               「当前生效：无」与「当前生效：本地」同屏矛盾（安装实测两轮复现） -->
          <el-tag v-if="embTarget.kind === 'local'" type="success" size="small" disable-transitions style="margin-left:8px">当前生效：本地 {{ embTarget.name }}（{{ embTarget.dims || '?' }} 维）</el-tag>
          <el-tag v-else-if="embTarget.kind === 'cloud'" type="primary" size="small" disable-transitions style="margin-left:8px">当前生效：云端 {{ embTarget.name }}</el-tag>
          <el-tag v-else type="info" size="small" disable-transitions style="margin-left:8px">当前生效：无（仅关键词检索）</el-tag>
        </template>
        <el-form label-width="170px" class="settings-form">
          <!-- BUG-5（20261129 拍板）：找料四档（照抄转写四档形态）——旧口径「本地选中即恒用本地」已修 -->
          <el-form-item>
            <template #label>找料档位 <HelpDot text="云端 Embedding 和本地模型谁优先：云优先（失败自动回本地，推荐配了云 Key 就用这个）/ 本地优先（失败回云）/ 仅云 / 仅本地。换档位或换模型后维度可能变化——需重建向量库才能正确检索。" /></template>
            <el-radio-group v-model="embChain" @change="onEmbChainChange">
              <el-radio value="cloud_first">云优先（失败回本地）</el-radio>
              <el-radio value="local_first">本地优先（失败回云）</el-radio>
              <el-radio value="cloud_only">仅云</el-radio>
              <el-radio value="local_only">仅本地</el-radio>
            </el-radio-group>
            <div class="tip" style="width:100%">
              <template v-if="embChain === 'cloud_first'">先用云端 Embedding（快且准），云不可用自动回本地模型。需在下方配置云端 Key（或留空复用对话模型）。</template>
              <template v-else-if="embChain === 'local_first'">本地模型先跑（不出本机），失败回云兜底。适合想省流量、偶尔接受慢速的用法。</template>
              <template v-else-if="embChain === 'cloud_only'">只用云端——云不可用时不建向量（检索退关键词档）。需已配置云 Key。</template>
              <template v-else>只用本地模型——文本绝不出本机（强承诺）。在「本地模型管理」选 Embedding 本地模型。</template>
            </div>
          </el-form-item>
          <el-form-item>
            <template #label>Base URL（推荐留空）</template>
            <el-input v-model="s.emb_base_url" placeholder="留空则自动复用对话模型的 Base URL / Key" clearable />
            <HelpDot text="DeepSeek 没有独立 Embedding 服务时留空即可，检索自动降档为「关键词检索档（keyword）」；追求检索质量可配硅基流动/通义的 Embedding（「向量检索档（vector）」）。" />
            <div class="tip">留空=复用对话模型；独立 Embedding 可提升检索质量</div>
          </el-form-item>
          <el-form-item>
            <template #label>Embedding 模型名（留空复用）</template>
            <el-input v-model="s.emb_model" placeholder="如 text-embedding-v3 / bge-m3" clearable />
          </el-form-item>
          <el-form-item>
            <template #label>向量维度（推荐 1536）</template>
            <el-select v-model="s.emb_dims" style="width:160px" filterable allow-create
              default-first-option placeholder="选择或输入维度" @change="onEmbDimsChange">
              <el-option label="512 维（jina/bge-mini 系）" value="512" />
              <el-option label="640 维（Harrier）" value="640" />
              <el-option label="768 维（bge-small）" value="768" />
              <el-option label="1024 维（bge-m3）" value="1024" />
              <el-option label="1536 维（OpenAI 系）" value="1536" />
              <el-option label="3072 维（text-embedding-3-large）" value="3072" />
            </el-select>
            <!-- BUG-5（拍板）：维度不同切换弹重建确认——change 时前端拦截提示 -->
            <div class="tip">必须与所选 Embedding 模型输出维度一致；修改后需重建知识库向量（下拉没有的维度可直接输入数字）</div>
            <el-alert v-if="dimsRebuildHint" type="warning" :closable="false" style="width:100%;margin-top:6px">
              <template #title>向量维度已变化（{{ dimsRebuildHint }}）——保存后需点「重建向量库」（身份证+知识库全量），否则语义检索不可用</template>
            </el-alert>
          </el-form-item>
          <el-form-item>
            <template #label>Embedding API Key</template>
            <el-input v-model="s.emb_api_key" type="password" show-password placeholder="留空复用对话 Key" clearable />
            <div style="margin-top:6px">
              <el-button size="small" :loading="testingCloudEmb" @click="testCloudEmbedding">测试连接（用上面填的云端配置）</el-button>
              <el-tag v-if="cloudEmbTestResult" :type="cloudEmbTestResult.ok ? 'success' : 'danger'"
                style="margin-left:8px;max-width:420px;white-space:normal">{{ cloudEmbTestResult.message }}</el-tag>
            </div>
            <div class="tip">先测试成功再保存，防止错误配置覆盖已存 Key；本地模型请到「本地模型管理」卡选（选中即生效）</div>
          </el-form-item>
          <!-- BUG-2（20261129 拍板）：Embedding 云配置库（照抄云 ASR 配置库形态） -->
          <el-form-item label="Embedding 配置库">
            <div style="width:100%">
              <div v-for="p in embProfiles" :key="p.name" class="profile-row">
                <el-tag v-if="p.name === embProfilesActive" type="success" size="small">生效中</el-tag>
                <b style="margin-left:6px">{{ p.name }}</b>
                <span class="tip" style="margin-left:6px">
                  {{ p.model || '未填模型' }} · {{ p.dims ? p.dims + ' 维 · ' : '' }}{{ p.has_key ? p.api_key_masked : '无 Key' }}
                </span>
                <el-button size="small" style="margin-left:8px" :disabled="p.name === embProfilesActive"
                  @click="activateEmbProfile(p.name)">设为生效</el-button>
                <el-button size="small" type="danger" plain @click="deleteEmbProfile(p.name)">删除</el-button>
              </div>
              <div v-if="!embProfiles.length" class="tip">
                还没有保存的配置——填好上方表单后取个名字点「另存为配置」，多套云端 Embedding（不同厂商/维度）随时一键切换。
              </div>
              <div style="margin-top:6px">
                <el-input v-model="newEmbProfileName" placeholder="配置名（如：硅基 bge-m3）" size="small"
                  style="width:240px" />
                <el-button size="small" type="primary" plain style="margin-left:6px" @click="saveEmbProfile">
                  另存为配置
                </el-button>
              </div>
            </div>
          </el-form-item>
          <!-- BUG-1（20261129 拍板）：模块级保存（只保存本区块） -->
          <el-form-item>
            <el-button type="primary" :loading="savingEmbBlock" @click="saveEmbBlock">保存（只保存本区块）</el-button>
            <div class="tip">未配置云端且无本地模型时，检索自动降级为关键词搜索（拍板批一⑤，保持现状）</div>
          </el-form-item>
        </el-form>
      </el-card>

      <el-card>
        <template #header><b>本地模型管理</b><HelpDot text="管理本地模型：选哪个模型、测一下好不好用、换模型后一键重建全库向量。不懂就保持默认。" /></template>
        <div class="tip" style="width:100%;margin-bottom:4px">
          <b>支持格式</b>：找料模型 = ONNX（*.onnx + tokenizer.json）；语音转写 = ONNX+tokens.txt（SenseVoice/Paraformer 等）或 model.bin（Whisper 系列）。
          不支持 GGUF/PyTorch 等格式（放入会提示）。HuggingFace 下载关键词：onnx、quantized、faster-whisper。
        </div>
        <el-form label-width="170px" class="settings-form">
          <!-- BUG-3（20261129 拍板）：GPU 开关重定义为「Embedding 模型 GPU 加速（DirectML）」
               默认开——不再关联 ASR（转写恒 CPU）；前置=检测到 DX12 显卡 -->
          <el-form-item>
            <template #label>Embedding 模型 GPU 加速（DirectML）<HelpDot text="只管「找料（Embedding）」的显卡加速：DirectML 已随包内置，任意 DX12 显卡（N 卡/A 卡/Intel 核显）实测约 2.7 倍提速，默认开启。不管理语音转写——转写恒 CPU（CUDA 组件未随包分发），长视频请用云 ASR（实测 98 分钟视频约 2 分钟出稿）。云 ASR/云 Embedding 不吃本机 GPU。" /></template>
            <div style="width:100%">
              <el-switch v-model="gpuEnabled" :disabled="!gpuState.ready" @change="saveGpuEnabled" />
              <el-tag v-if="gpuState.ready" type="success" size="small" style="margin-left:10px">{{ gpuState.msg }}</el-tag>
              <el-tag v-else type="info" size="small" style="margin-left:10px">{{ gpuState.msg }}</el-tag>
              <div class="tip" style="width:100%;margin-top:4px">
                前置：检测到 DX12 显卡且显存达标（{{ gpuState.msg || '检测中…' }}）。
                运行时：DirectML {{ gpuState.runtime_dml ? '可用' : '未安装' }}（找料加速用）；
                转写恒 CPU（CUDA 组件未随包分发，长视频请用云 ASR）——云 ASR/云 Embedding 不吃本机 GPU。
              </div>
            </div>
          </el-form-item>
          <el-form-item>
            <template #label>检索档位 <HelpDot text="vector=真实向量检索；keyword=Embedding 不可用时的关键词降级档；lite=本地模型轻量档。档位由配置自动判定，不用手改。" /></template>
            <el-tag :type="retrievalTier === 'vector' ? 'success' : (retrievalTier === 'keyword' ? 'warning' : 'info')">
              {{ tierLabel }}
            </el-tag>
            <div class="tip" style="width:100%">
              vector=向量检索（真实 Embedding）｜keyword=关键词检索（Embedding 不可用时的降级档）｜lite=轻量检索（本地模型）。
              档位由当前 Embedding 配置与本地模型自动判定
            </div>
          </el-form-item>
          <el-form-item>
            <template #label>ASR 本地模型</template>
            <el-select v-model="selectedAsrModel" placeholder="选择本地 ASR 模型（可留空用默认）" clearable style="width:320px">
              <el-option v-for="m in localModels.asr" :key="m.name || m.path"
                :label="m.label || m.name" :value="m.name">
                <div>{{ m.label || m.name }}</div>
                <div v-if="m.hint" style="font-size:12px;line-height:1.4;color:var(--vkb-text-3)">{{ m.hint }}</div>
              </el-option>
            </el-select>
            <div class="tip" style="width:100%">已安装的本地语音识别模型（SenseVoice 与 Whisper 两个系列）；选中保存即生效，换模型无需重启</div>
            <!-- N23（20261117 改）：禁自动下载——未预置模型需用户手动下载，给出路径说明 -->
            <div class="tip" style="width:100%;color:var(--vkb-warn)">
              SenseVoice 安装包已带，无需下载（CPU 极速推理，开箱即用）。Whisper 各档（tiny~large）不在安装包内——需手动下载：HF 仓库 Systran/faster-whisper-<档位>，解压后放入安装目录 backend\models\ 下（目录含 model.bin）；或保持默认 SenseVoice 不动。注意：转写显卡加速暂不提供（两引擎均默认 CPU，CUDA 组件未随包分发）——长视频转写请用云 ASR。
            </div>
          </el-form-item>
          <el-form-item>
            <template #label>Embedding 本地模型</template>
            <el-select v-model="selectedEmbModel" placeholder="选择本地 Embedding 模型（可留空走 API）" clearable style="width:320px">
              <el-option v-for="m in localModels.embedding" :key="m.path"
                :label="m.name + (m.dims ? `（${m.dims} 维）` : '')" :value="m.path" />
            </el-select>
            <el-button size="small" style="margin-left:8px" :loading="testingEmb" @click="testLocalEmbedding">
              测试连接
            </el-button>
            <el-tag v-if="embTestResult" :type="embTestResult.ok ? 'success' : 'danger'"
              style="margin-left:8px;max-width:360px;white-space:normal">
              {{ embTestResult.message }}
            </el-tag>
            <div class="tip" style="width:100%">对所选模型做一次向量化并显示维度与耗时；失败按「未配置/网络/接口」分类提示</div>
          </el-form-item>
          <el-form-item>
            <el-button size="small" :loading="scanningModels" @click="rescanModels">识别本地模型</el-button>
            <div class="tip" style="width:100%">放入新模型文件后点此刷新列表（自动读取维度、校验格式，无需重启服务）</div>
          </el-form-item>
          <el-form-item v-if="formatWarnings.length">
            <el-alert v-for="(w, i) in formatWarnings" :key="i" type="info" :closable="false"
              :title="w" style="width:100%;margin-bottom:6px" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" size="small" :loading="savingModelSel" @click="saveModelSelection">
              保存模型选择
            </el-button>
          </el-form-item>
          <!-- 模型/维度与已有向量不一致 → 需重建向量提示 -->
          <el-form-item v-if="needRebuildVectors">
            <el-alert type="warning" :closable="false" style="width:100%">
              <template #title>
                模型/维度与已有向量不一致（{{ rebuildHint || '需重建向量' }}）——重建后检索才能命中全部知识库
              </template>
              <el-button type="warning" size="small" :loading="rebuilding" @click="rebuildVectors()"
                style="margin-top:6px">
                一键重建向量库
              </el-button>
            </el-alert>
          </el-form-item>
          <el-form-item v-if="!needRebuildVectors">
            <template #label>一键重建向量库</template>
            <!-- BUG-6（20261129 拍板）：重建单选两档——默认全量 -->
            <el-radio-group v-model="rebuildScope" size="small" style="margin-right:10px">
              <el-radio-button value="all">身份证+知识库（全量）</el-radio-button>
              <el-radio-button value="kb">仅知识库</el-radio-button>
            </el-radio-group>
            <el-button type="warning" :loading="rebuilding" @click="rebuildVectors()">重建向量库</el-button>
            <div class="tip" style="width:100%">
              全量=知识库全部已入库视频重建+身份证库全量刷新；仅知识库=只重建已入知识库的视频（移出知识库/垃圾标记的按设计跳过）。更换 Embedding 模型/维度后必须重建才能正确检索（视频较多时耗时较长，期间可离开本页）
            </div>
            <el-progress v-if="rebuildVisible" :percentage="rebuildPercent" :status="rebuildStatus"
              :stroke-width="8" style="width:100%;margin-top:8px" />
            <div v-if="rebuildMsg" class="tip">{{ rebuildMsg }}</div>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" :loading="saving" @click="save">保存全部设置（全局，即时生效）</el-button>  <!-- B2：success 保留给成功反馈，保存类统一 primary -->
            <el-button @click="restoreDefaults">恢复推荐默认值（全页表单）</el-button>
            <!-- BUG-1（20261129 拍板）：全局按钮语义明示——各区块有模块级保存 -->
            <div class="tip">全局保存会连同模型/参数/搜索源/采集等**全部设置**一起保存；只想保存某个区块请用各区块的「保存（只保存本区块）」</div>
          </el-form-item>
        </el-form>
      </el-card>
</template>

<script setup lang="ts">
/** SettingsModelsTab：设置页「模型相关」tab（自 SettingsView.vue 拆分——模板原文逐字搬入零改动，
 *  标识符从 useSettingsState() 单例解构平铺，保证模板裸标识符在 setup 作用域可见）。 */
import { computed } from 'vue'
import HelpDot from '../../components/HelpDot.vue'
import SegmentProgress from '../../components/visual/SegmentProgress.vue'
import { useSettingsState } from './useSettings'

const state = useSettingsState() as Record<string, any>
const s = state.s // 设置表单 reactive（模板 s.xxx 访问；对应原 SettingsView 的 const s）
const {
  activateAsrProfile, activeProfile, applyAsrTpl, applyTemplate,
  asrChain, asrCloud, asrCloudTpl, asrDl,
  asrDlPercent, asrDlText, asrDownloading, asrProfiles,
  asrProfilesActive, asrState, asrTemplates, asrTplHint,
  builtinTemplates, chainPutsLocalFirst, cloudEmbTestResult, customTemplates,
  deepThinkQa, deepThinkSearch, deleteAsrProfile, deleteProfile,
  deleteTemplate, downloadAsrModel, embTarget, embTestResult,
  formatWarnings, gpuEnabled, gpuState, isCustomTpl,
  localModels, maxTokNum, needRebuildVectors, newProfileName,
  onAsrChainChange, profileTestMsg, profileTesting, profiles,
  profileTestOk,
  rebuildHint, rebuildMsg, rebuildPercent, rebuildScope, rebuildStatus,
  rebuildVectors, rebuildVisible, rebuilding, rescanModels,
  restoreDefaults, retrievalTier, save, saveAsProfile,
  saveAsrCloud, saveAsrProfile, saveGpuEnabled, saveModelSelection,
  saveTemplate, saving, savingModelSel,
  scanningModels, selectedAsrModel, selectedEmbModel,
  switchProfile, tempNum, test, testAsrProfile,
  testCloud, testCloudEmbedding, testCloudMsg, testLocal,
  testLocalEmbedding, testLocalMsg, testResult, testing,
  testingCloud, testingCloudEmb, testingEmb, testingLocal,
  tierLabel, tplName,
  // BUG-1~5（20261129）：模块级保存 + Embedding 四档/配置库 + GPU 重定义
  embChain, onEmbChainChange, onEmbDimsChange, dimsRebuildHint,
  embProfiles, embProfilesActive, newEmbProfileName,
  saveEmbProfile, activateEmbProfile, deleteEmbProfile,
  savingEmbBlock, saveEmbBlock, savingParamsBlock, saveParamsBlock,
  savingLlmBlock, saveLlmBlock, savingAsrBlock, saveAsrBlock,
} = state as any

// 04E·A：20 段等分的已完成段数（字节百分比 → 段数，钳 0-20）
const dlSegDone = computed(() => Math.max(0, Math.min(20, Math.round(((asrDlPercent.value as number) / 100) * 20))))
</script>

<style scoped>
/* label 加宽让「max_tokens（推荐 2048）」完整展示（图2 截断修复） */
.settings-form :deep(.el-form-item__label) { width: 170px; }
.settings-form { max-width: 760px; }
/* .tip 已收编至 ep-override.css 全局 */
/* 云 ASR 多配置库列表行（条5 快切版） */
.profile-row { display: flex; align-items: center; padding: 6px 0; font-size: 13px; flex-wrap: wrap; }
/* UI 重排（20261116）：ASR 当前应用 tag 组——窄屏换行不挤行 */
.app-tags { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
/* 04E·A 分段下载进度行 */
.dl-seg-row { display: flex; align-items: center; gap: 10px; }
.dl-pct { font-family: var(--vkb-font-mono); font-size: 12px; color: var(--vkb-text-2); min-width: 38px; text-align: right; }
</style>
