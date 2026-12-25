<template>
  <div class="page" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="onDrop" :class="{ dragging }">
    <div class="page-head">
      <div class="left">
        <button class="btn btn-ghost" @click="$router.push('/kb')">← 返回</button>
        <h3 class="kb-title">{{ kb?.name || '知识库' }} · 文档管理</h3>
      </div>
      <div class="right">
        <input v-model="filter.name" class="input filter-input" placeholder="按名称搜索" @keyup.enter="load" />
        <input v-model="filter.uploaded_start" class="input date-input" type="date" title="上传开始" />
        <input v-model="filter.uploaded_end" class="input date-input" type="date" title="上传结束" />
        <button class="btn btn-ghost" @click="load">查询</button>
        <button class="btn btn-ghost" @click="dlgUpload.visible = true">上传设置</button>
        <label class="btn btn-primary upload-btn">
          ⬆ 上传文档
          <input type="file" multiple accept=".txt,.docx,.pdf,.md" @change="onUpload" hidden />
        </label>
        <label class="btn btn-ghost upload-btn">
          上传文件夹
          <input type="file" multiple webkitdirectory directory @change="onUpload" hidden />
        </label>
        <button class="btn btn-ghost" @click="dlgSplit = true">拆分预览</button>
        <button class="btn btn-ghost danger" :disabled="!selectedIds.length" @click="removeBatch">
          批量删除{{ selectedIds.length ? `（${selectedIds.length}）` : '' }}
        </button>
      </div>
    </div>

    <div v-if="uploading" class="progress">
      处理中… {{ uploadPct }}%
    </div>

    <div class="card table-card">
      <table class="table">
        <thead>
          <tr>
            <th><input type="checkbox" :checked="allSelected" @change="toggleAll($event.target.checked)" title="全选" /></th>
            <th>文档名</th><th>格式</th><th>大小</th><th>块数</th>
            <th>状态</th><th>上传时间</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="d in list" :key="d.id">
            <td><input type="checkbox" v-model="selectedIds" :value="d.id" /></td>
            <td>{{ d.name }}</td>
            <td><span class="badge">{{ d.format }}</span></td>
            <td class="mono">{{ formatSize(d.size) }}</td>
            <td class="mono">{{ d.chunk_count }}</td>
            <td><span class="badge badge-blue">{{ d.status }}</span></td>
            <td class="mono">{{ d.uploaded_at?.slice(0, 19).replace('T', ' ') }}</td>
            <td class="actions">
              <button class="btn btn-link" @click="preview(d)">预览</button>
              <button class="btn btn-link" @click="showVersions(d)">版本</button>
              <button class="btn btn-link" @click="regenerate(d)">重建向量</button>
              <button class="btn btn-link" @click="showVectors(d)">向量</button>
              <button class="btn btn-link" @click="edit(d)">编辑</button>
              <button class="btn btn-link danger" @click="remove(d)">删除</button>
            </td>
          </tr>
          <tr v-if="!list.length"><td colspan="8" class="empty">暂无文档</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 预览 -->
    <el-dialog v-model="dlgPreview.visible" title="文档预览" width="760px" top="6vh">
      <div class="preview-body">
        <h4>原文</h4>
        <pre class="raw">{{ dlgPreview.raw }}</pre>
        <h4>文本块（{{ dlgPreview.chunks.length }}）</h4>
        <input v-model="previewKeyword" class="input chunk-search" placeholder="搜索文本块内容" />
        <div v-for="c in dlgPreview.chunks" :key="c.index" class="chunk">
          <span class="chunk-idx">#{{ c.index }}</span>
          <span v-html="highlight(c.text)"></span>
        </div>
      </div>
    </el-dialog>

    <!-- 上传拆分设置 -->
    <el-dialog v-model="dlgUpload.visible" title="上传拆分设置" width="420px">
      <div class="form">
        <div class="field">
          <label>chunk_size（文本块大小，留空使用系统默认）</label>
          <input v-model.number="uploadConfig.chunk_size" class="input" type="number" min="1" placeholder="如 500" />
        </div>
        <div class="field">
          <label>chunk_overlap（重叠长度，留空使用系统默认）</label>
          <input v-model.number="uploadConfig.chunk_overlap" class="input" type="number" min="0" placeholder="如 50" />
        </div>
        <p class="hint">设置会应用到之后的上传；重叠长度必须小于分块大小。</p>
      </div>
      <template #footer>
        <button class="btn btn-primary" @click="dlgUpload.visible = false">确定</button>
      </template>
    </el-dialog>

    <!-- 编辑 -->
    <el-dialog v-model="dlgEdit.visible" title="编辑文档内容" width="760px">
      <textarea v-model="dlgEdit.content" class="input edit-area" rows="16"></textarea>
      <template #footer>
        <button class="btn btn-ghost" @click="dlgEdit.visible = false">取消</button>
        <button class="btn btn-primary" @click="saveEdit">保存（自动重建向量）</button>
      </template>
    </el-dialog>

    <!-- 版本管理 -->
    <el-dialog v-model="dlgVersions.visible" title="文档版本管理" width="680px">
      <div class="version-doc">{{ dlgVersions.doc_name }}</div>
      <div v-if="!dlgVersions.items.length" class="muted">暂无版本记录</div>
      <div v-for="v in dlgVersions.items" :key="v.id" class="version-item">
        <div class="version-main">
          <strong>v{{ v.version }}</strong>
          <span class="muted">{{ v.created_at?.slice(0, 19).replace('T', ' ') }} · {{ v.size }} 字</span>
          <div class="version-preview">{{ v.content_preview }}</div>
        </div>
        <button class="btn btn-link" @click="rollbackVersion(v)">回滚到此版本</button>
      </div>
    </el-dialog>

    <!-- 拆分预览 -->
    <el-dialog v-model="dlgSplit" title="拆分预览" width="640px">
      <div class="form">
        <textarea v-model="splitInput.text" class="input" rows="4" placeholder="粘贴一段文本试拆分"></textarea>
        <div class="row">
          <div class="field"><label>chunk_size</label><input v-model.number="splitInput.chunk_size" class="input" type="number" /></div>
          <div class="field"><label>chunk_overlap</label><input v-model.number="splitInput.chunk_overlap" class="input" type="number" /></div>
          <button class="btn btn-primary" @click="doSplit">拆分</button>
        </div>
        <div v-if="splitResult.length" class="split-result">
          <div v-for="(c, i) in splitResult" :key="i" class="chunk"><span class="chunk-idx">#{{ i }}</span><span>{{ c }}</span></div>
        </div>
      </div>
    </el-dialog>


    <el-dialog v-model="dlgVectors.visible" title="向量预览" width="780px" top="6vh">
      <div class="vector-head">
        <span>{{ dlgVectors.doc_name }}：{{ dlgVectors.count }} 个向量块</span>
        <input v-model="vectorQuery" class="input vector-query" placeholder="输入问题计算相似度" @keyup.enter="refreshVectors" />
        <button class="btn btn-ghost" @click="refreshVectors">计算</button>
        <button class="btn btn-ghost" @click="normalizeCurrentVectors">归一化</button>
        <button class="btn btn-ghost" @click="dedupCurrentVectors">去重</button>
      </div>
      <div class="vector-list">
        <div v-for="item in dlgVectors.items" :key="item.id" class="vector-item">
          <div class="vector-meta">#{{ item.chunk_index }} · {{ item.dimension }}d · 相似度 {{ item.similarity ?? '—' }} · {{ item.id }}</div>
          <div class="vector-values mono">[{{ item.vector_head.join(', ') }}]</div>
          <div class="vector-text">{{ item.text_preview }}</div>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, ref, reactive, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { docApi, kbApi } from '@/api'
import { ElMessage, ElMessageBox } from 'element-plus'

const route = useRoute()
const kbId = Number(route.params.id)
const kb = ref(null)
const list = ref([])
const filter = reactive({ name: '', uploaded_start: '', uploaded_end: '' })
const uploading = ref(false)
const uploadPct = ref(0)
const dragging = ref(false)
const previewKeyword = ref('')
const vectorQuery = ref('')
const selectedIds = ref([])
const uploadConfig = reactive({ chunk_size: null, chunk_overlap: null })

const dlgPreview = reactive({ visible: false, raw: '', chunks: [] })
const dlgEdit = reactive({ visible: false, id: null, content: '' })
const dlgVectors = reactive({ visible: false, doc_id: null, doc_name: '', count: 0, items: [] })
const dlgUpload = reactive({ visible: false })
const dlgVersions = reactive({ visible: false, doc_id: null, doc_name: '', items: [] })
const dlgSplit = ref(false)
const splitInput = reactive({ text: '', chunk_size: 500, chunk_overlap: 50 })
const splitResult = ref([])

onMounted(load)

const allSelected = computed(() => list.value.length > 0 && selectedIds.value.length === list.value.length)

function toggleAll(checked) {
  selectedIds.value = checked ? list.value.map((d) => d.id) : []
}

async function load() {
  kb.value = await kbApi.get(kbId)
  list.value = await docApi.list(kbId, { name: filter.name || undefined, uploaded_start: filter.uploaded_start || undefined, uploaded_end: filter.uploaded_end || undefined })
  selectedIds.value = selectedIds.value.filter((id) => list.value.some((d) => d.id === id))
}

async function onUpload(e) {
  const files = Array.from(e.target?.files || e.dataTransfer?.files || [])
  if (!files.length) return
  const fd = new FormData()
  files.forEach((f) => fd.append('files', f))
  if (uploadConfig.chunk_size !== null && uploadConfig.chunk_size !== '') fd.append('chunk_size', String(uploadConfig.chunk_size))
  if (uploadConfig.chunk_overlap !== null && uploadConfig.chunk_overlap !== '') fd.append('chunk_overlap', String(uploadConfig.chunk_overlap))
  uploading.value = true
  uploadPct.value = 0
  try {
    const result = await docApi.upload(kbId, fd, (p) => {
      uploadPct.value = Math.min(60, Math.round((p.loaded / p.total) * 60))
    })
    if (result?.task_id) {
      await pollVectorTask(result.task_id)
    }
    const items = result?.items || []
    const failed = items.filter((item) => !item.ok)
    const succeeded = items.filter((item) => item.ok).length
    if (failed.length) {
      ElMessage.warning(`${failed.length} 个文件失败：${failed.map((item) => `${item.name}（${item.msg}）`).join('；')}`)
    }
    if (succeeded) ElMessage.success(`已上传 ${succeeded} 个文档，向量已生成`)
    await load()
  } finally {
    uploading.value = false
    if (e.target) e.target.value = ''
  }
}

function onDrop(e) {
  dragging.value = false
  onUpload(e)
}

async function preview(d) {
  const data = await docApi.get(d.id)
  dlgPreview.raw = data.raw
  dlgPreview.chunks = data.chunks
  previewKeyword.value = ''
  dlgPreview.visible = true
}

function edit(d) {
  dlgEdit.id = d.id
  dlgEdit.content = ''
  dlgEdit.visible = true
  // 异步加载原文
  docApi.get(d.id).then((data) => {
    dlgEdit.content = data.raw
  })
}

async function saveEdit() {
  uploading.value = true
  uploadPct.value = 0
  try {
    const data = await docApi.edit(dlgEdit.id, { content: dlgEdit.content })
    if (data?.task_id) await pollVectorTask(data.task_id)
    ElMessage.success('已保存并重建向量')
    dlgEdit.visible = false
    await load()
  } finally {
    uploading.value = false
  }
}

async function showVersions(d) {
  const data = await docApi.versions(d.id)
  dlgVersions.doc_id = d.id
  dlgVersions.doc_name = d.name
  dlgVersions.items = data
  dlgVersions.visible = true
}

async function rollbackVersion(version) {
  try {
    await ElMessageBox.confirm(`回滚到版本 v${version.version}？当前内容会先保存为一个新版本。`, '版本回滚', { type: 'warning' })
  } catch {
    return
  }
  uploading.value = true
  uploadPct.value = 0
  try {
    const data = await docApi.rollback(dlgVersions.doc_id, version.id)
    if (data?.task_id) await pollVectorTask(data.task_id)
    ElMessage.success(`已回滚到 v${version.version}`)
    dlgVersions.visible = false
    await load()
  } finally {
    uploading.value = false
  }
}


async function showVectors(d) {
  const data = await docApi.vectors(d.id, vectorQuery.value ? { query: vectorQuery.value } : undefined)
  dlgVectors.doc_id = d.id
  dlgVectors.doc_name = data.doc_name
  dlgVectors.count = data.count
  dlgVectors.items = data.items
  dlgVectors.visible = true
}

async function refreshVectors() {
  if (!dlgVectors.doc_id) return
  await showVectors({ id: dlgVectors.doc_id })
}

async function normalizeCurrentVectors() {
  if (!dlgVectors.doc_id) return
  const data = await docApi.normalizeVectors(dlgVectors.doc_id)
  ElMessage.success(`已归一化 ${data.normalized} 个向量`)
  await refreshVectors()
}

async function dedupCurrentVectors() {
  if (!dlgVectors.doc_id) return
  const data = await docApi.dedupVectors(dlgVectors.doc_id)
  ElMessage.success(`已删除 ${data.removed} 个重复向量`)
  await showVectors({ id: dlgVectors.doc_id })
  await load()
}

async function regenerate(d) {
  uploading.value = true
  uploadPct.value = 0
  try {
    const data = await docApi.regenerate(d.id)
    if (data?.task_id) await pollVectorTask(data.task_id)
    ElMessage.success('向量已重建')
    await load()
  } finally {
    uploading.value = false
  }
}

async function pollVectorTask(taskId) {
  for (let i = 0; i < 240; i++) {
    const task = await docApi.task(taskId)
    uploadPct.value = task.progress || 0
    if (task.status === 'done') { uploadPct.value = 100; return task }
    if (task.status === 'error') throw new Error(task.error || '向量任务失败')
    await new Promise((resolve) => setTimeout(resolve, 600))
  }
  throw new Error('向量任务超时')
}

async function remove(d) {
  try {
    await ElMessageBox.confirm(`删除文档「${d.name}」及其向量？`, '确认', { type: 'warning' })
  } catch {
    return
  }
  await docApi.remove(d.id)
  ElMessage.success('已删除')
  await load()
}

async function removeBatch() {
  if (!selectedIds.value.length) return
  try {
    await ElMessageBox.confirm(`确定删除选中的 ${selectedIds.value.length} 个文档及其向量？`, '批量删除', { type: 'warning' })
  } catch {
    return
  }
  const data = await docApi.removeBatch(selectedIds.value.join(','))
  ElMessage.success(`已删除 ${data?.deleted ?? selectedIds.value.length} 个文档`)
  selectedIds.value = []
  await load()
}

async function doSplit() {
  const data = await docApi.splitPreview({
    text: splitInput.text,
    chunk_size: splitInput.chunk_size,
    chunk_overlap: splitInput.chunk_overlap,
  })
  splitResult.value = data.chunks
}


function escapeHtml(text) {
  return String(text || '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]))
}

function highlight(text) {
  const safe = escapeHtml(text)
  const keyword = previewKeyword.value.trim()
  if (!keyword) return safe
  const escaped = keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return safe.replace(new RegExp(escaped, 'gi'), (match) => `<mark>${match}</mark>`)
}

function formatSize(bytes) {
  if (!bytes) return '0'
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1024 / 1024).toFixed(2) + ' MB'
}
</script>

<style scoped>
.page.dragging { outline: 2px dashed var(--link); outline-offset: -8px; background: var(--link-bg-soft); }
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--sp-6);
}
.left {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}
.kb-title {
  font-size: 16px;
}
.right {
  display: flex;
  gap: var(--sp-2);
  flex-wrap: wrap;
  justify-content: flex-end;
}
.filter-input { width: 160px; }
.date-input { width: 145px; }
.upload-btn {
  cursor: pointer;
}
.progress {
  margin-bottom: var(--sp-4);
  padding: 10px var(--sp-4);
  background: var(--link-bg-soft);
  border-radius: var(--radius-sm);
  color: var(--link-deep);
  font-size: 13px;
}
.table-card {
  padding: 0;
  overflow: hidden;
}
.table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.table th {
  text-align: left;
  padding: 12px var(--sp-4);
  background: var(--canvas-soft);
  color: var(--body);
  font-weight: 500;
  border-bottom: 1px solid var(--hairline);
}
.table td {
  padding: 12px var(--sp-4);
  border-bottom: 1px solid var(--hairline);
}
.table tr:last-child td {
  border-bottom: none;
}
.mono {
  font-family: var(--font-mono);
}
.actions {
  display: flex;
  gap: 2px;
}
.actions .btn-link {
  padding: 0 6px;
  height: 26px;
  font-size: 12px;
}
.danger {
  color: var(--error) !important;
}
.empty {
  text-align: center;
  color: var(--mute);
  padding: var(--sp-8);
}
.preview-body {
  max-height: 70vh;
  overflow: auto;
}
.raw {
  background: var(--canvas-soft);
  padding: var(--sp-3);
  border-radius: var(--radius-sm);
  white-space: pre-wrap;
  font-size: 12px;
  max-height: 200px;
  overflow: auto;
  margin: 0 0 var(--sp-4);
}
.chunk {
  display: flex;
  gap: var(--sp-2);
  padding: 8px var(--sp-3);
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  margin-bottom: 6px;
  font-size: 12px;
  line-height: 1.6;
}
.chunk-idx {
  color: var(--mute);
  font-family: var(--font-mono);
  flex-shrink: 0;
}
.edit-area {
  font-family: var(--font-mono);
  font-size: 12px;
}
.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.row {
  display: flex;
  gap: var(--sp-3);
  align-items: flex-end;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.field label {
  font-size: 12px;
  color: var(--body);
}
.split-result {
  max-height: 320px;
  overflow: auto;
}

.vector-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: var(--sp-3); font-size: 13px; color: var(--body); flex-wrap: wrap; }
.vector-query { width: 220px; }
.chunk-search { margin-bottom: 10px; }
.vector-list { max-height: 68vh; overflow: auto; display: flex; flex-direction: column; gap: 8px; }
.vector-item { border: 1px solid var(--hairline); border-radius: var(--radius-sm); padding: 10px; background: var(--canvas); }
.vector-meta { font-size: 12px; color: var(--mute); margin-bottom: 6px; }
.vector-values { font-size: 11px; color: var(--body); overflow-wrap: anywhere; margin-bottom: 6px; }
.vector-text { font-size: 12px; color: var(--ink); line-height: 1.6; }
.hint { font-size: 12px; color: var(--mute); line-height: 1.6; margin: 0; }
.muted { color: var(--mute); font-size: 12px; }
.version-doc { font-size: 13px; color: var(--body); margin-bottom: 10px; }
.version-item { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--hairline); }
.version-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.version-preview { white-space: pre-wrap; color: var(--body); max-height: 40px; overflow: hidden; }
</style>
