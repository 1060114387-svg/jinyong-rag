<template>
  <div class="page">
    <div class="page-head">
      <div class="filters">
        <input v-model="filter.keyword" class="input" placeholder="关键词" @keyup.enter="load" />
        <input v-model="filter.user_id" class="input" placeholder="用户ID" @keyup.enter="load" />
        <select v-model="filter.kb_id" class="input"><option value="">全部知识库</option><option v-for="kb in kbs" :key="kb.id" :value="kb.id">{{ kb.name }}</option></select>
        <input v-model="filter.start" class="input date-input" type="datetime-local" title="开始时间" />
        <input v-model="filter.end" class="input date-input" type="datetime-local" title="结束时间" />
        <button class="btn btn-ghost" @click="load">查询</button>
        <button class="btn btn-ghost" @click="exportLogs">导出 CSV</button>
        <button class="btn btn-ghost danger" @click="cleanupLogs">清理30天前</button>
      </div>
    </div>

    <div class="stats">
      <div class="stat-card">
        <div class="stat-num">{{ analytics.total || 0 }}</div>
        <div class="stat-label">对话总数</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ analytics.avg_response_ms || 0 }}ms</div>
        <div class="stat-label">平均响应</div>
      </div>
      <div class="stat-card">
        <div class="stat-num">{{ analytics.success_rate || 0 }}%</div>
        <div class="stat-label">检索成功率</div>
      </div>
      <div class="stat-card wide">
        <div class="stat-label">热门问题 Top</div>
        <div class="hot-list">
          <div v-for="h in analytics.hot_questions" :key="h.question" class="hot-item">
            <span class="hot-q">{{ h.question }}</span>
            <span class="hot-c">{{ h.count }}</span>
          </div>
          <span v-if="!analytics.hot_questions?.length" class="muted">暂无数据</span>
        </div>
      </div>
      <div class="stat-card wide">
        <div class="stat-label">知识库命中分布</div>
        <div class="hot-list">
          <div v-for="h in analytics.kb_hits" :key="h.kb_name" class="hot-item">
            <span class="hot-q">{{ h.kb_name }}</span>
            <span class="hot-c">{{ h.count }}</span>
          </div>
          <span v-if="!analytics.kb_hits?.length" class="muted">暂无数据</span>
        </div>
      </div>
      <div class="stat-card wide">
        <div class="stat-label">用户活跃度 Top</div>
        <div class="hot-list">
          <div v-for="u in analytics.user_activity" :key="u.user_id" class="hot-item">
            <span class="hot-q">{{ u.username }}（#{{ u.user_id }}）</span>
            <span class="hot-c">{{ u.count }}</span>
          </div>
          <span v-if="!analytics.user_activity?.length" class="muted">暂无数据</span>
        </div>
      </div>
      <div class="stat-card wide">
        <div class="stat-label">近 7 日对话趋势</div>
        <div class="trend">
          <div v-for="d in analytics.daily_trend" :key="d.date" class="trend-item">
            <div class="bar" :style="{ height: trendHeight(d.count) }"></div>
            <span>{{ d.date?.slice(5) }}</span>
            <strong>{{ d.count }}</strong>
          </div>
        </div>
      </div>
    </div>

    <div class="card table-card">
      <table class="table">
        <thead>
          <tr><th>提问</th><th>回答</th><th>来源数</th><th>耗时</th><th>用户</th><th>时间</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="l in list" :key="l.id">
            <td class="q">{{ l.question }}</td>
            <td class="a">{{ l.answer?.slice(0, 80) }}…</td>
            <td class="mono">{{ l.sources?.length || 0 }}</td>
            <td class="mono">{{ l.response_ms }}ms</td>
            <td class="mono">{{ l.user_id }}</td>
            <td class="mono">{{ l.created_at?.slice(0, 19).replace('T', ' ') }}</td>
            <td><button class="btn btn-link" @click="showDetail(l)">详情</button></td>
          </tr>
          <tr v-if="!list.length"><td colspan="7" class="empty">暂无日志</td></tr>
        </tbody>
      </table>
      <div class="pager">
        <button class="btn btn-ghost" @click="prev" :disabled="filter.page <= 1">上一页</button>
        <span class="page-info">第 {{ filter.page }} 页 / 共 {{ total }} 条</span>
        <button class="btn btn-ghost" @click="next" :disabled="filter.page * filter.size >= total">下一页</button>
      </div>
    </div>

    <el-dialog v-model="detailDlg.visible" title="对话日志详情" width="760px" top="6vh">
      <div v-if="detailDlg.log" class="detail">
        <div class="detail-meta">
          <span>日志 #{{ detailDlg.log.id }}</span>
          <span>用户 #{{ detailDlg.log.user_id }}</span>
          <span>{{ detailDlg.log.created_at?.slice(0, 19).replace('T', ' ') }}</span>
          <span>{{ detailDlg.log.response_ms }} ms</span>
        </div>
        <div v-if="trace.llm_status" class="detail-meta">
          <span v-if="trace.timing_ms?.retrieval != null">检索 {{ trace.timing_ms.retrieval }} ms</span>
          <span v-if="trace.timing_ms?.answer_total != null">组织回答 {{ trace.timing_ms.answer_total }} ms</span>
          <span>模型{{ modelStatus[trace.llm_status] || trace.llm_status }}</span>
          <span v-if="trace.llm_attempts">{{ modelCalls(trace.llm_attempts, trace.llm_retry_reason) }}</span>
          <span v-if="trace.llm_model">{{ trace.llm_model }}</span>
          <span v-if="trace.llm_tokens">输入 {{ trace.llm_tokens.input }} · 输出 {{ trace.llm_tokens.output }} tokens</span>
          <span v-if="trace.timing_ms?.model != null">其中模型调用 {{ trace.timing_ms.model }} ms</span>
          <span v-if="trace.llm_error_type">{{ trace.llm_error_type }}</span>
        </div>
        <h4>提问</h4>
        <div class="detail-text">{{ detailDlg.log.question }}</div>
        <h4>回答</h4>
        <pre class="detail-answer">{{ detailDlg.log.answer }}</pre>
        <template v-if="detailDlg.log.sources?.length">
          <h4>来源（{{ detailDlg.log.sources.length }}）</h4>
          <div v-for="(src, i) in detailDlg.log.sources" :key="i" class="detail-source">
            <div><strong>{{ src.doc_name }}</strong> · {{ src.kb_name }} · 检索分 {{ Number(src.score || 0).toFixed(2) }}</div>
            <div class="muted">{{ src.text }}</div>
          </div>
        </template>
        <details class="trace-details">
          <summary>检索参数与追踪信息</summary>
          <pre>{{ JSON.stringify(detailDlg.log.retrieval_params || {}, null, 2) }}</pre>
        </details>
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { modelStatus, modelCalls } from '@/chat/format.js'
import { kbApi, logApi } from '@/api'
import { ElMessage } from 'element-plus'

const list = ref([])
const kbs = ref([])
const total = ref(0)
const analytics = ref({})
const filter = reactive({ keyword: '', user_id: '', kb_id: '', start: '', end: '', page: 1, size: 20 })
const detailDlg = reactive({ visible: false, log: null })

const trace = computed(() => detailDlg.log?.retrieval_params?.trace || {})
onMounted(() => {
  kbApi.list().then((data) => { kbs.value = data }).catch(() => {})
  load()
  loadAnalytics()
})

async function load() {
  const data = await logApi.list({
    ...buildFilterParams(),
    page: filter.page,
    size: filter.size,
  })
  list.value = data.items
  total.value = data.total
}

async function loadAnalytics() {
  try {
    analytics.value = await logApi.analytics()
  } catch {}
}

function prev() { if (filter.page > 1) { filter.page--; load() } }
function next() { if (filter.page * filter.size < total.value) { filter.page++; load() } }

async function exportLogs() {
  try {
    const blob = await logApi.export(buildFilterParams())
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'chat_logs.csv'
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('导出成功')
  } catch {}
}


async function cleanupLogs() {
  const data = await logApi.cleanup({ days: 30 })
  ElMessage.success(`已清理 ${data.deleted} 条日志`)
  await load()
  await loadAnalytics()
}

function buildFilterParams() {
  const params = {}
  if (filter.keyword) params.keyword = filter.keyword
  if (filter.user_id) params.user_id = Number(filter.user_id)
  if (filter.kb_id) params.kb_id = Number(filter.kb_id)
  if (filter.start) params.start = toApiDate(filter.start)
  if (filter.end) params.end = toApiDate(filter.end)
  return params
}

async function showDetail(log) {
  const data = await logApi.get(log.id)
  detailDlg.log = data || log
  detailDlg.visible = true
}

function toApiDate(value) {
  return value ? value.replace('T', ' ') : ''
}

function trendHeight(count) {
  const max = Math.max(...(analytics.value.daily_trend || []).map((d) => d.count), 1)
  return `${Math.max(8, Math.round((count / max) * 64))}px`
}
</script>

<style scoped>
.page-head { margin-bottom: var(--sp-6); }
.filters { display: flex; gap: var(--sp-2); flex-wrap: wrap; }
.filters .input { width: 160px; }
.filters .date-input { width: 190px; }
.stats { display: grid; grid-template-columns: repeat(3, minmax(160px, 1fr)); gap: var(--sp-4); margin-bottom: var(--sp-6); }
.stat-card { background: var(--canvas); border: 1px solid var(--hairline); border-radius: var(--radius-md); padding: var(--sp-4); }
.stat-num { font-size: 24px; font-weight: 600; font-family: var(--font-mono); }
.stat-label { font-size: 12px; color: var(--mute); margin-top: 4px; }
.hot-list { margin-top: 8px; display: flex; flex-direction: column; gap: 4px; }
.hot-item { display: flex; justify-content: space-between; font-size: 12px; }
.hot-q { color: var(--body); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 70%; }
.hot-c { color: var(--link); font-family: var(--font-mono); }
.trend { display: flex; align-items: end; gap: 10px; min-height: 96px; margin-top: 10px; }
.trend-item { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; gap: 4px; font-size: 11px; color: var(--mute); }
.bar { width: 100%; max-width: 28px; border-radius: 4px 4px 0 0; background: var(--ink); transition: height 0.18s ease; }
.trend-item strong { color: var(--ink); font-family: var(--font-mono); font-size: 11px; }
.muted { color: var(--mute); font-size: 12px; }
.table-card { padding: 0; overflow: hidden; }
.table { width: 100%; border-collapse: collapse; font-size: 13px; }
.table th { text-align: left; padding: 12px var(--sp-4); background: var(--canvas-soft); color: var(--body); font-weight: 500; border-bottom: 1px solid var(--hairline); }
.table td { padding: 10px var(--sp-4); border-bottom: 1px solid var(--hairline); vertical-align: top; }
.q { max-width: 240px; }
.a { max-width: 280px; color: var(--body); }
.mono { font-family: var(--font-mono); }
.empty { text-align: center; color: var(--mute); padding: var(--sp-8); }
.danger { color: var(--error) !important; }
.pager { display: flex; align-items: center; gap: var(--sp-3); padding: var(--sp-3) var(--sp-4); justify-content: center; }
.page-info { font-size: 12px; color: var(--mute); }
.detail-meta { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--mute); margin-bottom: 12px; }
.detail h4 { margin: 14px 0 6px; font-size: 13px; }
.detail-text, .detail-answer { margin: 0; padding: 10px; border: 1px solid var(--hairline); border-radius: var(--radius-sm); background: var(--canvas-soft); font-size: 13px; line-height: 1.7; }
.detail-answer { white-space: pre-wrap; font-family: var(--font-sans); }
.detail-source { padding: 8px 10px; margin-bottom: 6px; border: 1px solid var(--hairline); border-radius: var(--radius-sm); font-size: 12px; line-height: 1.6; }
.trace-details { margin-top: 14px; font-size: 12px; }
.trace-details pre { max-height: 220px; overflow: auto; padding: 10px; background: var(--canvas-soft); border-radius: var(--radius-sm); white-space: pre-wrap; }
</style>
