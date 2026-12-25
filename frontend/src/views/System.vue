<template>
  <div class="page">
    <div class="page-head">
      <button class="btn btn-primary" @click="save" :disabled="!params">保存参数</button>
      <button class="btn btn-ghost" @click="reload">⟳ 热加载配置</button>
    </div>

    <div class="grid">
      <div class="card">
        <div class="card-head">
          <h3 class="card-title">Embedding 模型</h3>
          <button class="btn btn-link" @click="openModelCreate">+ 添加模型</button>
        </div>
        <div v-for="m in models" :key="m.id" class="model-item">
          <div>
            <div class="model-name">{{ m.name }} <span v-if="m.is_default" class="badge badge-blue">默认</span></div>
            <div class="model-path mono">{{ m.path }} · {{ m.dim }}d</div>
            <div class="model-desc">{{ m.description || '—' }}</div>
          </div>
          <div class="model-actions">
            <button v-if="!m.is_default" class="btn btn-link" @click="setDefault(m)">设为默认</button>
            <button class="btn btn-link" @click="openModelEdit(m)">编辑</button>
            <button class="btn btn-link danger" @click="removeModel(m)">删除</button>
          </div>
        </div>
        <button class="btn btn-ghost scan-btn" @click="scanModels">扫描本地模型目录</button>
      </div>

      <div class="card">
        <h3 class="card-title">系统参数</h3>
        <div v-if="params" class="form-grid">
          <label class="field"><span>检索超时（秒）</span><input v-model.number="params.retrieval.timeout_seconds" class="input" type="number" /></label>
          <label class="field"><span>接口超时（秒，兼容项）</span><input v-model.number="params.app.request_timeout" class="input" type="number" /></label>
          <label class="field"><span>登录失败锁定次数</span><input v-model.number="params.app.login_max_fail" class="input" type="number" /></label>
          <label class="field"><span>登录锁定时长（分钟）</span><input v-model.number="params.app.login_lock_minutes" class="input" type="number" /></label>
          <label class="field"><span>默认拆分大小</span><input v-model.number="params.document.default_chunk_size" class="input" type="number" /></label>
          <label class="field"><span>默认重叠</span><input v-model.number="params.document.default_chunk_overlap" class="input" type="number" /></label>
          <label class="field"><span>上传限制（MB）</span><input v-model.number="params.document.max_file_size_mb" class="input" type="number" /></label>
          <label class="field full"><span>允许格式</span><input v-model="allowedFormatsText" class="input" placeholder="txt, docx, pdf, md" /></label>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">检索与对话配置</h3>
        <div v-if="params" class="form-grid">
          <label class="field"><span>默认 top_k</span><input v-model.number="params.retrieval.default_top_k" class="input" type="number" /></label>
          <label class="field"><span>相似度阈值</span><input v-model.number="params.retrieval.default_score_threshold" class="input" type="number" step="0.01" /></label>
          <label class="field"><span>答案最大长度</span><input v-model.number="params.retrieval.max_answer_length" class="input" type="number" /></label>
          <label class="field"><span>上下文轮数</span><input v-model.number="params.chat.max_context_turns" class="input" type="number" /></label>
          <label class="field"><span>上下文 token</span><input v-model.number="params.chat.max_context_tokens" class="input" type="number" /></label>
          <label class="field"><span>Embedding batch_size</span><input v-model.number="params.embedding.batch_size" class="input" type="number" /></label>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">存储与缓存配置</h3>
        <div v-if="params" class="form-grid">
          <label class="field full"><span>上传目录</span><input v-model="params.storage.upload_dir" class="input" /></label>
          <label class="field full"><span>版本目录</span><input v-model="params.storage.version_dir" class="input" /></label>
          <label class="field full"><span>Chroma 向量目录</span><input v-model="params.storage.chroma_dir" class="input" /></label>
          <label class="field"><span>模型缓存目录</span><input v-model="params.embedding.cache_dir" class="input" /></label>
          <label class="check-field"><input v-model="params.cache.enabled" type="checkbox" /> 启用 Embedding 查询缓存</label>
          <label class="field"><span>向量缓存 TTL（秒）</span><input v-model.number="params.cache.vector_ttl" class="input" type="number" /></label>
          <label class="field"><span>过期日志自动清理（天，0=关闭）</span><input v-model.number="params.logs.retention_days" class="input" type="number" /></label>
          <label class="field"><span>自动清理检查间隔（小时）</span><input v-model.number="params.logs.auto_cleanup_hours" class="input" type="number" /></label>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">安全与规则配置</h3>
        <div v-if="params" class="form-grid">
          <label class="field full"><span>敏感词（逗号分隔，回答中自动脱敏）</span><textarea v-model="sensitiveWordsText" class="input" rows="3"></textarea></label>
          <label class="field full"><span>拒答关键词（逗号分隔，命中后直接拒答）</span><textarea v-model="refusalKeywordsText" class="input" rows="3"></textarea></label>
          <label class="field full"><span>拒答话术</span><input v-model="params.security.refusal_message" class="input" /></label>
          <label class="field full"><span>通用对话规则（每行：关键词=回答）</span><textarea v-model="dialogueRulesText" class="input" rows="4"></textarea></label>
          <label class="field full"><span>语义纠错词典（每行：错词=正确词）</span><textarea v-model="correctionsText" class="input" rows="4"></textarea></label>
          <label class="field full"><span>问题重写（每行：原词=替换词）</span><textarea v-model="questionRewritesText" class="input" rows="4"></textarea></label>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">大模型生成</h3>
        <div v-if="params" class="form-grid">
          <label class="check-field full"><input v-model="params.llm.enabled" type="checkbox" /> 启用 大模型生成</label>
          <label class="field full"><span>API 地址</span><input v-model="params.llm.base_url" class="input" /></label>
          <label class="field"><span>模型</span><input v-model="params.llm.model" class="input" /></label>
          <label class="field"><span>temperature</span><input v-model.number="params.llm.temperature" class="input" type="number" step="0.1" /></label>
          <label class="field"><span>max_tokens</span><input v-model.number="params.llm.max_tokens" class="input" type="number" /></label>
          <label class="field"><span>超时（秒）</span><input v-model.number="params.llm.timeout" class="input" type="number" /></label>
        </div>
        <p class="tip">启用后，模型依据本次授权资料组织回答。请求失败或输出无效时，界面会标明本地回退。请通过后端环境变量 LLM_API_KEY 提供密钥。</p>
      </div>
    </div>

    <el-dialog v-model="modelDlg.visible" :title="modelDlg.id ? '编辑 Embedding 模型' : '添加 Embedding 模型'" width="460px">
      <div class="form-grid">
        <label class="field full"><span>名称</span><input v-model="modelDlg.form.name" class="input" /></label>
        <label class="field full"><span>路径 / 模型 ID</span><input v-model="modelDlg.form.path" class="input" /></label>
        <label class="field"><span>向量维度</span><input v-model.number="modelDlg.form.dim" class="input" type="number" /></label>
        <label class="check-field"><input v-model="modelDlg.form.is_default" type="checkbox" /> 设为默认模型</label>
        <label class="field full"><span>描述</span><input v-model="modelDlg.form.description" class="input" /></label>
      </div>
      <template #footer>
        <button class="btn btn-ghost" @click="modelDlg.visible = false">取消</button>
        <button class="btn btn-primary" @click="saveModel">保存</button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { systemApi } from '@/api'
import { ElMessage, ElMessageBox } from 'element-plus'

const models = ref([])
const params = ref(null)
const modelDlg = reactive({
  visible: false,
  id: null,
  form: { name: '', path: '', dim: 1024, description: '', is_default: false },
})

const sensitiveWordsText = computed({
  get: () => params.value?.security?.sensitive_words?.join(', ') || '',
  set: (value) => {
    if (!params.value) return
    params.value.security ||= {}
    params.value.security.sensitive_words = value.split(/[,，\n]/).map((v) => v.trim()).filter(Boolean)
  },
})

const refusalKeywordsText = computed({
  get: () => params.value?.security?.refusal_keywords?.join(', ') || '',
  set: (value) => {
    if (!params.value) return
    params.value.security ||= {}
    params.value.security.refusal_keywords = value.split(/[,，\n]/).map((v) => v.trim()).filter(Boolean)
  },
})

const dialogueRulesText = computed({
  get: () => (params.value?.security?.dialogue_rules || []).map((r) => `${r.keyword || ''}=${r.answer || ''}`).join('\n'),
  set: (value) => {
    if (!params.value) return
    params.value.security ||= {}
    params.value.security.dialogue_rules = value.split('\n').map((line) => {
      const idx = line.indexOf('=')
      if (idx <= 0) return null
      return { keyword: line.slice(0, idx).trim(), answer: line.slice(idx + 1).trim() }
    }).filter((item) => item?.keyword && item?.answer)
  },
})

const correctionsText = computed({
  get: () => Object.entries(params.value?.security?.corrections || {}).map(([k, v]) => `${k}=${v}`).join('\n'),
  set: (value) => {
    if (!params.value) return
    params.value.security ||= {}
    const result = {}
    value.split('\n').forEach((line) => {
      const idx = line.indexOf('=')
      if (idx <= 0) return
      const wrong = line.slice(0, idx).trim()
      const right = line.slice(idx + 1).trim()
      if (wrong && right) result[wrong] = right
    })
    params.value.security.corrections = result
  },
})

const questionRewritesText = computed({
  get: () => Object.entries(params.value?.security?.question_rewrites || {}).map(([k, v]) => `${k}=${v}`).join('\n'),
  set: (value) => {
    if (!params.value) return
    params.value.security ||= {}
    const result = {}
    value.split('\n').forEach((line) => {
      const idx = line.indexOf('=')
      if (idx <= 0) return
      const original = line.slice(0, idx).trim()
      const rewritten = line.slice(idx + 1).trim()
      if (original && rewritten) result[original] = rewritten
    })
    params.value.security.question_rewrites = result
  },
})

const allowedFormatsText = computed({
  get: () => params.value?.document?.allowed_formats?.join(', ') || '',
  set: (value) => {
    if (!params.value) return
    params.value.document.allowed_formats = value.split(',').map((v) => v.trim()).filter(Boolean)
  },
})

onMounted(load)

async function load() {
  try { models.value = await systemApi.models() } catch {}
  try { params.value = await systemApi.params() } catch {}
}

async function scanModels() {
  const data = await systemApi.scanModels()
  ElMessage.success(`扫描完成，发现 ${data.count} 个模型`)
  await load()
}

async function setDefault(m) {
  await systemApi.setDefaultModel(m.id)
  ElMessage.success('已设为默认')
  await load()
}

function openModelCreate() {
  modelDlg.id = null
  modelDlg.form = { name: '', path: '', dim: 1024, description: '', is_default: models.value.length === 0 }
  modelDlg.visible = true
}

function openModelEdit(m) {
  modelDlg.id = m.id
  modelDlg.form = {
    name: m.name,
    path: m.path,
    dim: m.dim,
    description: m.description || '',
    is_default: !!m.is_default,
  }
  modelDlg.visible = true
}

async function saveModel() {
  if (!modelDlg.form.name?.trim()) {
    ElMessage.warning('请输入模型名称')
    return
  }
  if (modelDlg.id) {
    await systemApi.updateModel(modelDlg.id, modelDlg.form)
  } else {
    await systemApi.addModel(modelDlg.form)
  }
  ElMessage.success('保存成功')
  modelDlg.visible = false
  await load()
}

async function removeModel(m) {
  try {
    await ElMessageBox.confirm(`删除模型「${m.name}」？`, '确认', { type: 'warning' })
  } catch {
    return
  }
  await systemApi.deleteModel(m.id)
  ElMessage.success('已删除')
  await load()
}

async function reload() {
  await systemApi.reload()
  ElMessage.success('配置已重新加载')
  await load()
}

async function save() {
  if (!params.value) return
  params.value = await systemApi.updateParams(params.value)
  ElMessage.success('参数已保存')
}
</script>

<style scoped>
.page-head { display: flex; justify-content: flex-end; gap: var(--sp-2); margin-bottom: var(--sp-6); }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: var(--sp-4); }
.card-title { font-size: 15px; margin-bottom: var(--sp-4); }
.card-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--sp-4); }
.card-head .card-title { margin-bottom: 0; }
.model-item { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 10px 0; border-bottom: 1px solid var(--hairline); }
.model-actions { display: flex; gap: 2px; flex-shrink: 0; }
.model-desc { font-size: 11px; color: var(--mute); margin-top: 2px; }
.model-item:last-child { border-bottom: none; }
.model-name { font-size: 14px; font-weight: 500; }
.model-path { font-size: 11px; color: var(--mute); margin-top: 2px; }
.mono { font-family: var(--font-mono); }
.kv-list { display: flex; flex-direction: column; gap: 10px; }
.kv { display: flex; justify-content: space-between; font-size: 13px; }
.kv span:first-child { color: var(--body); }
.tip { font-size: 12px; color: var(--mute); margin-top: var(--sp-3); line-height: 1.6; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-3); }
.field { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: var(--body); }
.field.full, .check-field.full { grid-column: 1 / -1; }
.check-field { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--body); }
.check-field input { width: 16px; height: 16px; }
.scan-btn { margin-top: var(--sp-3); }
</style>
