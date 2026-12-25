import { computed, ref } from 'vue'

function optionalNumber(value) {
  if (value === '' || value == null) return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

// 读请求按选中顺序生效。写请求固定会话 ID，避免等待期间切换会话导致误写。
export function useChatSessions(api) {
  const sessions = ref([])
  const activeId = ref(null)
  const messages = ref([])
  const filter = ref({ document_format: '', uploaded_start: '', uploaded_end: '', score_threshold: null, top_k: null })
  const reading = ref(false)
  const writing = ref(false)
  const sendingTo = ref(null)
  const busy = computed(() => reading.value || writing.value)
  const generating = computed(() => sendingTo.value != null && sendingTo.value === activeId.value)
  let revision = 0

  function settings() {
    return {
      top_k: optionalNumber(filter.value.top_k),
      score_threshold: optionalNumber(filter.value.score_threshold),
    }
  }

  function activate(session) {
    revision++
    activeId.value = session?.id ?? null
    messages.value = []
    filter.value.top_k = session?.top_k ?? null
    filter.value.score_threshold = session?.score_threshold ?? null
    reading.value = false
  }

  async function selectSession(id) {
    const session = sessions.value.find(item => item.id === id)
    if (!session) return
    activate(session)
    const request = revision
    reading.value = true
    try {
      const history = await api.getMessages(id)
      if (request !== revision) return
      // 切走再选回时，生成结果有可能先于历史返回。按消息 ID 合并，防止丢失或重复。
      if (messages.value.length) {
        const ids = new Set(history.map(item => item.id))
        messages.value = history.concat(messages.value.filter(item => !ids.has(item.id)))
      } else {
        messages.value = history
      }
    } finally {
      if (request === revision) reading.value = false
    }
  }

  async function loadSessions() {
    reading.value = true
    try {
      sessions.value = await api.listSessions()
    } finally {
      reading.value = false
    }
    if (sessions.value.length) await selectSession(sessions.value[0].id)
  }

  async function write(operation) {
    if (busy.value) return false
    writing.value = true
    try {
      return await operation(activeId.value)
    } finally {
      writing.value = false
    }
  }

  async function createSession() {
    const request = revision
    const session = await api.createSession({ title: '新对话 ' + new Date().toLocaleTimeString(), ...settings() })
    sessions.value.unshift(session)
    // 新会话没有消息，无需再发一次历史查询。
    if (request === revision) activate(session)
    return session.id
  }

  function sendQuestion(question, kbIds) {
    return write(async id => {
      const { document_format, uploaded_start, uploaded_end } = filter.value
      const payload = {
        question, kb_ids: [...kbIds], ...settings(),
        document_format: document_format || null,
        uploaded_start: uploaded_start || null,
        uploaded_end: uploaded_end || null,
      }
      const target = id ?? await createSession()
      sendingTo.value = target
      try {
        const message = await api.sendMessage(target, payload)
        if (activeId.value !== target) return true
        if (!messages.value.some(item => item.id === message.id)) messages.value.push(message)
        return true
      } finally {
        sendingTo.value = null
      }
    })
  }

  function saveSettings() {
    return write(async id => {
      if (id == null) return false
      const data = await api.updateSessionSettings(id, settings())
      const session = sessions.value.find(item => item.id === id)
      if (session) Object.assign(session, { top_k: data.top_k, score_threshold: data.score_threshold })
      return activeId.value === id
    })
  }

  function deleteSession(id) {
    return write(async () => {
      await api.deleteSession(id)
      sessions.value = sessions.value.filter(item => item.id !== id)
      if (activeId.value !== id) return
      if (sessions.value.length) await selectSession(sessions.value[0].id)
      else activate(null)
    })
  }

  function clearContext() {
    return write(async id => {
      if (id == null) return false
      await api.clearMessages(id)
      if (id !== activeId.value) return false
      revision++
      reading.value = false
      messages.value = []
      return true
    })
  }

  function rollback(turn, confirm) {
    return write(async id => {
      const request = revision
      if (id == null || !(await confirm()) || request !== revision) return false
      await api.rollback(id, turn)
      if (id === activeId.value) await selectSession(id)
      return true
    })
  }

  return {
    sessions, activeId, messages, filter, busy, generating, reading,
    loadSessions, selectSession, newSession: () => write(createSession),
    sendQuestion, saveSettings, deleteSession, clearContext, rollback,
  }
}
