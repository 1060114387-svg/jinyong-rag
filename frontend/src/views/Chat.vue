<template>
  <div class="chat-wrap">
    <!-- 会话列表 -->
    <div class="sessions">
      <div class="session-head">
        <button class="btn btn-primary new-session" @click="newSession" :disabled="busy">
          <span class="btn-ico">+</span>
          <span>新对话</span>
        </button>
      </div>
      <div class="session-list">
        <div
          v-for="s in sessions"
          :key="s.id"
          class="session-item"
          :class="{ active: s.id === activeId }"
          @click="selectSession(s.id)"
        >
          <span class="session-dot"></span>
          <span class="s-title">{{ s.title }}</span>
          <button class="s-del" :disabled="busy" title="删除会话" @click.stop="delSession(s.id)">×</button>
        </div>
        <div v-if="!sessions.length" class="session-empty">暂无会话</div>
      </div>
    </div>

    <!-- 对话区 -->
    <div class="conv">
      <div class="conv-head">
        <div>
          <div class="conv-title">金庸武侠问答</div>
          <div class="conv-sub">人物、武功、门派、情节检索增强回答</div>
        </div>
        <div class="conv-status">
          <span class="status-dot"></span>
          <span>{{ selectedKbIds.length ? `已选 ${selectedKbIds.length} 个库` : '未选择知识库' }}</span>
        </div>
      </div>

      <div class="messages" ref="msgBox">
        <div v-if="reading" class="muted">正在加载会话…</div>
        <div v-else-if="!messages.length && !generating" class="empty">
          <div class="empty-icon">侠</div>
          <h3>金庸武侠知识问答</h3>
          <p>问我关于人物、武功、门派、兵器、情节的任何问题</p>
          <div class="quick">
            <button
              v-for="q in quickQuestions"
              :key="q"
              class="quick-item"
              :disabled="busy" @click="sendQuick(q)"
            >{{ q }}</button>
          </div>
        </div>

        <div v-for="(m, i) in messages" :key="m.id" class="turn">
          <div class="msg user">
            <div class="bubble">{{ m.question }}</div>
          </div>
          <div class="msg bot">
            <div class="bot-mark">答</div>
            <div class="bubble">
              <div class="answer" v-html="renderAnswer(m.answer)"></div>
              <details v-if="m.sources?.length" class="sources-panel">
                <summary>查看依据 · {{ m.sources.length }} 条</summary>
                <div class="source-list">
                  <div v-for="src in m.sources" :key="`${src.kb_id}-${src.doc_id}-${src.chunk_index}`" class="source-item" @click="openSource(src)">
                    <div class="source-head">
                      <span class="source-doc">{{ src.doc_name }}</span>
                      <span class="source-score" title="用于排列检索结果，不代表答案的正确概率">检索分 {{ Number(src.score || 0).toFixed(2) }}</span>
                    </div>
                    <div class="source-meta">{{ src.kb_name }} · chunk {{ src.chunk_index }}</div>
                    <div class="source-text">{{ src.text }}</div>
                  </div>
                </div>
              </details>
              <div v-if="m.related?.length" class="related-list">
                <span class="related-label">继续追问：</span>
                <button v-for="r in m.related" :key="r" class="related-chip" :disabled="busy" @click="sendQuick(r)">{{ r }}</button>
              </div>
              <div class="turn-meta">
                <span>#{{ i + 1 }}</span>
                <span v-if="m.answer_mode">{{ m.answer_mode }}</span>
                <span v-if="m.model_name && m.model_used">{{ m.model_name }}</span>
                <span v-if="m.model_attempts">{{ modelCalls(m.model_attempts, m.model_retry_reason) }}</span>
                <span v-if="m.timing_ms?.model != null" :title="modelDetail(m)">模型 {{ m.timing_ms.model }} ms</span>
                <span v-if="m.model_tokens?.output != null" :title="modelDetail(m)">输入 {{ m.model_tokens.input }} · 输出 {{ m.model_tokens.output }} tokens</span>
                <span v-if="modelNote(m)" class="model-note">{{ modelNote(m) }}</span>
                <span :title="timingDetail(m)">总计 {{ m.response_ms === 0 ? '不足 1' : m.response_ms }} ms</span>
                <button class="rollback" :disabled="busy" @click="rollback(i + 1)">回滚到此轮</button>
              </div>
            </div>
          </div>
        </div>

        <div v-if="generating" class="msg bot">
          <div class="bot-mark">答</div>
          <div class="bubble loading-bubble">
            <span class="typing"><i></i><i></i><i></i></span>
          </div>
        </div>
      </div>

      <div class="composer">
        <div class="kb-selector">
          <span class="kb-label">检索知识库：</span>
          <label v-for="kb in kbs" :key="kb.id" class="kb-chip" :class="{ active: selectedKbIds.includes(kb.id) }">
            <input type="checkbox" :value="kb.id" v-model="selectedKbIds" />
            {{ kb.name }}
          </label>
          <span v-if="!kbs.length" class="muted">暂无可用知识库，请联系管理员授权</span>
        </div>
        <details class="retrieval-filter-panel">
          <summary>高级检索过滤</summary>
          <div class="retrieval-filters" aria-label="检索过滤条件">
            <select v-model="retrievalFilter.document_format" class="input filter-select" title="按文档格式过滤">
              <option value="">全部格式</option>
              <option value="txt">txt</option>
              <option value="md">md</option>
              <option value="docx">docx</option>
              <option value="pdf">pdf</option>
            </select>
            <label class="filter-field">
              <span>上传起始</span>
              <input v-model="retrievalFilter.uploaded_start" class="input filter-date" type="date" title="只检索此日期之后上传的文档" />
            </label>
            <label class="filter-field">
              <span>上传截止</span>
              <input v-model="retrievalFilter.uploaded_end" class="input filter-date" type="date" title="只检索此日期之前上传的文档" />
            </label>
            <input v-model.number="retrievalFilter.score_threshold" class="input filter-score" type="number" min="0" max="1" step="0.05" title="相似度阈值，越高检索越严格" placeholder="相似度阈值" />
            <input v-model.number="retrievalFilter.top_k" class="input filter-score" type="number" min="1" max="100" step="1" title="检索结果数量 top_k" placeholder="top_k" />
            <button class="btn btn-ghost" :disabled="busy" @click="saveSessionSettings" title="把 top_k 与相似度阈值保存为当前会话默认">保存为会话设置</button>
          </div>
        </details>
        <textarea
          maxlength="2000"
          v-model="input"
          class="input composer-input"
          placeholder="输入你的问题，回车发送（Shift+回车换行）"
          @keydown.enter.exact.prevent="send"
          :disabled="busy"
          rows="2"
        ></textarea>
        <div class="composer-actions">
          <span class="kb-tip">{{ selectedKbIds.length ? `已选 ${selectedKbIds.length} 个知识库` : '请选择知识库' }}</span>
          <button class="btn btn-ghost" @click="clearContext" :disabled="busy">清空</button>
          <button class="btn btn-primary send-btn" @click="send" :disabled="busy || !input.trim()">
            <span>发送</span>
            <span class="send-arrow">↵</span>
          </button>
        </div>
      </div>
    </div>
    <el-dialog v-model="sourceDlg.visible" title="引用片段" width="780px" top="6vh">
      <div class="source-dialog-meta">{{ sourceDlg.doc_name }} · chunk {{ sourceDlg.chunk_index }}</div>
      <pre class="source-dialog-raw">{{ sourceDlg.raw }}</pre>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, watch, onMounted } from 'vue'
import { chatApi, kbApi } from '@/api'
import { ElMessage, ElMessageBox } from 'element-plus'

import { useChatSessions } from '@/chat/useChatSessions.js'
import { modelNote, modelDetail, modelCalls, timingDetail, renderAnswer } from '@/chat/format.js'

const {
  sessions, activeId, messages, filter: retrievalFilter, busy, generating, reading,
  loadSessions, selectSession, newSession, sendQuestion, saveSettings, deleteSession,
  clearContext: clearMessages, rollback: rollbackMessages,
} = useChatSessions(chatApi)
const input = ref('')
const quickQuestions = ref([])
const kbs = ref([])
const selectedKbIds = ref([])
const sourceDlg = ref({ visible: false, doc_name: '', chunk_index: '', raw: '' })
const msgBox = ref(null)

watch(() => messages.value.at(-1), () => {
  if (msgBox.value) msgBox.value.scrollTop = msgBox.value.scrollHeight
}, { flush: 'post' })

onMounted(async () => {
  // 三个独立请求并行加载，错误由统一的 HTTP 拦截器提示。
  await Promise.allSettled([
    loadSessions(),
    chatApi.quickQuestions().then(items => { quickQuestions.value = items }),
    kbApi.list().then(items => {
      kbs.value = items
      const initial = items.find(kb => kb.name.includes('百科')) ?? items[0]
      selectedKbIds.value = initial ? [initial.id] : []
    }),
  ])
})

async function confirmed(message) {
  try {
    await ElMessageBox.confirm(message, '确认', { type: 'warning' })
    return true
  } catch {
    return false
  }
}

async function delSession(id) {
  if (await confirmed('删除该会话及其所有对话？')) await deleteSession(id)
}

async function send() {
  const q = input.value.trim()
  if (!q || busy.value) return
  if (!/[\p{L}\p{N}]/u.test(q)) return ElMessage.warning('请填写有效问题')
  if (!selectedKbIds.value.length) return ElMessage.warning(kbs.value.length ? '请先选择知识库' : '暂无可用知识库，请联系管理员授权')
  const id = activeId.value
  input.value = ''
  try {
    await sendQuestion(q, selectedKbIds.value)
  } catch {
    if ((id == null || id === activeId.value) && !input.value) input.value = q
  }
}

function sendQuick(q) {
  if (busy.value) return
  input.value = q
  return send()
}

async function saveSessionSettings() {
  if (!activeId.value) return ElMessage.warning('请先选择会话')
  if (await saveSettings()) ElMessage.success('已保存为当前会话的默认检索设置')
}

async function clearContext() {
  if (await clearMessages()) ElMessage.success('已清空上下文')
}

function rollback(turn) {
  return rollbackMessages(turn, () => confirmed(`回滚到第 ${turn} 轮？之后的对话将被删除。`))
}

function openSource(src) {
  sourceDlg.value = {
    visible: true,
    doc_name: src.doc_name,
    chunk_index: src.chunk_index,
    raw: src.text || '',
  }
}
</script>

<style scoped>
.chat-wrap {
  display: flex;
  height: 100%;
  min-height: 0;
  background: var(--canvas);
  border: 1px solid var(--hairline);
  border-radius: var(--radius-md);
  overflow: hidden;
  box-shadow: var(--shadow-sm);
}
.sessions {
  width: 260px;
  border-right: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: #fbfbfb;
}
.session-head {
  padding: var(--sp-3);
  border-bottom: 1px solid var(--hairline);
}
.new-session {
  width: 100%;
  height: 34px;
}
.btn-ico {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  font-size: 16px;
  line-height: 1;
}
.session-list {
  flex: 1;
  overflow: auto;
  padding: var(--sp-3);
}
.session-item {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-size: 13px;
  color: var(--body);
  margin-bottom: 4px;
  border: 1px solid transparent;
  transition: background 0.16s ease, border-color 0.16s ease, transform 0.16s ease;
}
.session-item:hover {
  background: var(--canvas);
  border-color: var(--hairline);
}
.session-item.active {
  background: var(--canvas);
  color: var(--ink);
  border-color: var(--ink);
  box-shadow: var(--shadow-sm);
}
.session-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--hairline-strong);
  flex: 0 0 auto;
}
.session-item.active .session-dot {
  background: var(--link);
}
.s-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.s-del {
  opacity: 0;
  width: 22px;
  height: 22px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--mute);
  cursor: pointer;
  font-size: 16px;
  line-height: 1;
}
.session-item:hover .s-del {
  opacity: 1;
}
.s-del:hover {
  color: var(--error);
  background: var(--error-soft);
}
.session-empty {
  padding: var(--sp-4);
  color: var(--mute);
  font-size: 12px;
  text-align: center;
}

.conv {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background:
    linear-gradient(var(--canvas), var(--canvas)) padding-box,
    radial-gradient(circle at top left, rgba(0, 112, 243, 0.08), transparent 34%) border-box;
}
.conv-head {
  min-height: 58px;
  padding: 0 var(--sp-6);
  border-bottom: 1px solid var(--hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  background: rgba(255, 255, 255, 0.86);
  backdrop-filter: blur(10px);
}
.conv-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--ink);
}
.conv-sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--mute);
}
.conv-status {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  font-size: 12px;
  color: var(--body);
  background: var(--canvas);
}
.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--link);
  box-shadow: 0 0 0 3px rgba(0, 112, 243, 0.12);
}
.messages {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: var(--sp-6) clamp(20px, 4vw, 64px);
  scroll-behavior: smooth;
}
.empty {
  text-align: center;
  max-width: 760px;
  margin: 7vh auto 0;
  padding: var(--sp-10) var(--sp-6);
  color: var(--mute);
}
.empty-icon {
  width: 58px;
  height: 58px;
  margin: 0 auto var(--sp-4);
  border: 1px solid var(--hairline);
  border-radius: var(--radius-md);
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--canvas);
  color: var(--ink);
  font-size: 24px;
  font-weight: 700;
  font-family: serif;
  box-shadow: var(--shadow-sm);
}
.empty h3 {
  font-size: 24px;
  margin-bottom: var(--sp-2);
}
.empty p {
  margin: 0;
}
.quick {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  justify-content: center;
  margin-top: var(--sp-6);
}
.quick-item {
  padding: 9px 13px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  background: var(--canvas);
  cursor: pointer;
  font-size: 13px;
  color: var(--body);
  transition: border-color 0.15s ease, color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease;
}
.quick-item:hover {
  border-color: var(--ink);
  color: var(--ink);
  transform: translateY(-1px);
  box-shadow: var(--shadow-sm);
}

.turn {
  width: min(100%, 1160px);
  margin: 0 auto var(--sp-8);
  animation: turn-in 0.18s ease both;
}
.msg {
  display: flex;
  margin-bottom: var(--sp-3);
  gap: 10px;
}
.msg.user {
  justify-content: flex-end;
}
.bubble {
  max-width: min(820px, 76%);
  padding: 12px 15px;
  border-radius: var(--radius-md);
  font-size: 14px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.msg.user .bubble {
  background: var(--ink);
  color: #fff;
  border-bottom-right-radius: var(--radius-sm);
  box-shadow: var(--shadow-sm);
}
.msg.bot .bubble {
  width: min(820px, calc(100% - 44px));
  max-width: min(820px, calc(100% - 44px));
  background: var(--canvas);
  border: 1px solid var(--hairline);
  border-bottom-left-radius: var(--radius-sm);
  box-shadow: var(--shadow-sm);
}
.bot-mark {
  width: 28px;
  height: 28px;
  margin-top: 5px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  background: var(--canvas);
  color: var(--ink);
  font-size: 12px;
  font-weight: 700;
}
.answer :deep(.src-mark) {
  color: var(--link);
  font-weight: 500;
}
.answer :deep(.md-h) {
  font-size: 15px;
  font-weight: 600;
  margin: 0 0 6px;
  color: var(--ink);
}
.answer :deep(strong) {
  font-weight: 600;
  color: var(--ink);
}
.answer :deep(.md-p) { margin: 0 0 4px; }
.answer :deep(.md-p:last-child) { margin-bottom: 0; }
.answer :deep(ul), .answer :deep(ol) { margin: 4px 0 6px; padding-left: 22px; }
.answer :deep(li) { margin: 2px 0; }
.answer :deep(code) { padding: 1px 5px; border-radius: 4px; background: var(--canvas-soft); font-family: var(--font-mono); font-size: 12px; }
.related-list { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 10px; }
.related-label { font-size: 12px; color: var(--mute); }
.related-chip {
  border: 1px solid var(--hairline);
  border-radius: 999px;
  background: var(--canvas-soft);
  color: var(--link-deep);
  font-size: 12px;
  padding: 3px 10px;
  cursor: pointer;
}
.related-chip:hover { border-color: var(--link); background: var(--link-bg-soft); }
.model-note { color: #a25825; }
.turn-meta {
  flex-wrap: wrap;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--hairline);
  font-size: 11px;
  color: var(--mute);
  display: flex;
  gap: 12px;
  font-family: var(--font-mono);
}
.sources-panel {
  margin-top: 10px;
  border-top: 1px solid var(--hairline);
  padding-top: 8px;
}
.sources-panel summary {
  width: fit-content;
  cursor: pointer;
  color: var(--link);
  font-size: 12px;
  font-weight: 500;
  user-select: none;
}
.source-list {
  display: grid;
  gap: 8px;
  margin-top: 8px;
}
.source-item {
  padding: 9px 10px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  background: var(--canvas-soft);
}
.source-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
}
.source-doc {
  color: var(--ink);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.source-score {
  font-family: var(--font-mono);
  color: var(--link);
}
.source-meta {
  margin-top: 2px;
  color: var(--mute);
  font-family: var(--font-mono);
  font-size: 11px;
}
.source-text {
  margin-top: 6px;
  color: var(--body);
  font-size: 12px;
  line-height: 1.6;
}
.rollback {
  border: 0;
  background: none;
  font: inherit;
  padding: 0;
  cursor: pointer;
  color: var(--link);
}
.typing {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
}
.typing i {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--mute);
  animation: typing 1s infinite ease-in-out;
}
.typing i:nth-child(2) {
  animation-delay: 0.12s;
}
.typing i:nth-child(3) {
  animation-delay: 0.24s;
}
.loading-bubble {
  min-width: 72px;
}

.composer {
  border-top: 1px solid var(--hairline);
  flex: 0 0 auto;
  padding: var(--sp-3) clamp(20px, 4vw, 64px);
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(10px);
}
.composer > * {
  max-width: 1160px;
  margin-left: auto;
  margin-right: auto;
}
.kb-selector {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: var(--sp-2);
}
.kb-label {
  font-size: 12px;
  color: var(--mute);
}
.kb-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  font-size: 12px;
  color: var(--body);
  cursor: pointer;
  user-select: none;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}
.kb-chip input {
  display: none;
}
.kb-chip.active {
  background: var(--ink);
  color: #fff;
  border-color: var(--ink);
}
.muted {
  color: var(--mute);
  font-size: 12px;
}
.composer-input {
  width: 100%;
  min-height: 54px;
  max-height: 180px;
  resize: vertical;
}
.composer-actions {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-2);
}
.kb-tip {
  flex: 1;
  font-size: 12px;
  color: var(--mute);
}
.send-btn {
  min-width: 82px;
}
.send-arrow {
  font-family: var(--font-mono);
  opacity: 0.76;
}

@keyframes turn-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@keyframes typing {
  0%, 80%, 100% {
    transform: translateY(0);
    opacity: 0.35;
  }
  40% {
    transform: translateY(-4px);
    opacity: 1;
  }
}

@media (max-width: 900px) {
  .chat-wrap {
    height: 100%;
  }
  .sessions {
    display: none;
  }
  .conv-head {
    padding: 0 var(--sp-4);
  }
  .messages {
    padding: var(--sp-4);
  }
  .bubble {
    max-width: 88%;
  }
  .composer {
    padding: var(--sp-3);
  }
  .kb-tip {
    display: none;
  }
}

.retrieval-filter-panel {
  margin: 0 0 8px;
}
.retrieval-filter-panel summary {
  display: inline-flex;
  align-items: center;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  color: var(--body);
  background: var(--canvas);
  font-size: 12px;
  cursor: pointer;
  user-select: none;
}
.retrieval-filter-panel summary:hover {
  border-color: var(--ink);
  color: var(--ink);
}
.retrieval-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  flex-wrap: wrap;
}
.filter-field { display: inline-flex; align-items: center; gap: 6px; color: var(--mute); font-size: 12px; }
.filter-field span { white-space: nowrap; }
.filter-select { width: 130px; }
.filter-date { width: 150px; }

.source-item { cursor: pointer; }
.source-item:hover { border-color: var(--ink); }
.filter-score { width: 110px; }
.source-dialog-meta { font-size: 12px; color: var(--mute); margin-bottom: 8px; }
.source-dialog-raw { white-space: pre-wrap; max-height: 68vh; overflow: auto; background: var(--canvas-soft); padding: var(--sp-3); border-radius: var(--radius-sm); font-size: 12px; line-height: 1.7; }
</style>
