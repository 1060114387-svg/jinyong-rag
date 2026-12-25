export const modelStatus = {
  not_assistant: '判定为非助手问题', invalid_format: '返回格式无效', invalid_citation: '引用无效', insufficient: '未找到充分依据', disabled: '未启用',
  not_called: '未调用', accepted: '回答已采用', empty: '返回空内容', incomplete: '回答不完整',
  internal_format: '返回了内部格式', unsupported_entity: '回答含无依据的专名',
  error: '调用失败', rejected: '回答未通过校验',
}

export function modelNote(message) {
  const status = message.model_status
  if (!status || message.model_used || status === 'not_called') return ''
  if (status === 'not_assistant') return '模型仅判断了提问类型'
  return `模型${modelStatus[status] || '输出未通过校验'}`
}

export function modelCalls(attempts, retryReason) {
  if (!attempts) return ''
  const count = `模型调用 ${attempts} 次`
  if (!retryReason) return count
  const reason = modelStatus[retryReason] || '首次回答未通过校验'
  return `${count}（${reason}，已重试）`
}

export function modelDetail(message) {
  const usage = message.model_tokens
  if (usage?.output == null) return '调用在线模型耗时，已计入总时间'
  return `输入 ${usage.input} tokens，输出 ${usage.output} tokens，耗时已计入总时间`
}

export function timingDetail(message) {
  const timing = message.timing_ms || {}
  const details = ['后端处理时间，不含浏览器与网络传输']
  if (timing.retrieval != null) details.push(`检索 ${timing.retrieval} ms`)
  if (timing.answer_total != null) details.push(`组织回答 ${timing.answer_total} ms`)
  if (timing.model != null) details.push(`其中模型调用 ${timing.model} ms`)
  return details.join('，')
}

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

function renderInline(raw) {
  let html = escapeHtml(raw)
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>')
  html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
  html = html.replace(/【来源：(.+?)】/g, '<span class="src-mark">【来源：$1】</span>')
  return html
}

export function renderAnswer(text) {
  if (!text) return ''
  // 轻量 Markdown：标题、有序/无序列表、行内代码、加粗、【来源】高亮。
  const lines = String(text).replace(/\r\n/g, '\n').split('\n')
  let html = ''
  let listType = ''
  const closeList = () => {
    if (listType) {
      html += `</${listType}>`
      listType = ''
    }
  }
  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      closeList()
      continue
    }
    const heading = line.match(/^(#{1,3})\s+(.+)$/)
    if (heading) {
      closeList()
      const tag = `h${heading[1].length + 2}`
      html += `<${tag} class="md-h">${renderInline(heading[2])}</${tag}>`
      continue
    }
    const item = line.match(/^(?:([-*•])\s+|\d+[.、]\s*)(.+)$/)
    if (item) {
      const type = item[1] ? 'ul' : 'ol'
      if (listType !== type) {
        closeList()
        listType = type
        html += `<${listType}>`
      }
      html += `<li>${renderInline(item[2])}</li>`
      continue
    }
    closeList()
    html += `<p class="md-p">${renderInline(line)}</p>`
  }
  closeList()
  return html
}
