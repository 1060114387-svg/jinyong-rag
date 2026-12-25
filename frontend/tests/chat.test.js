import test from 'node:test'
import assert from 'node:assert/strict'
import { useChatSessions } from '../src/chat/useChatSessions.js'
import { renderAnswer, modelNote, timingDetail, modelDetail, modelCalls } from '../src/chat/format.js'

function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

function twoSessions(api) {
  const chat = useChatSessions({ getMessages: async () => [], ...api })
  chat.sessions.value = [{ id: 1, top_k: 5 }, { id: 2, top_k: 7 }]
  return chat
}

test('A → B → A 连续切换，只接受最后一次加载的历史', async () => {
  const first = deferred(), second = deferred(), last = deferred()
  const requests = [first, second, last]
  const chat = twoSessions({ getMessages: () => requests.shift().promise })
  const reads = [chat.selectSession(1), chat.selectSession(2), chat.selectSession(1)]
  second.resolve([{ id: 2 }])
  await reads[1]
  assert.equal(chat.busy.value, true)
  last.resolve([{ id: 3 }])
  await reads[2]
  first.resolve([{ id: 1 }])
  await reads[0]
  assert.deepEqual(chat.messages.value, [{ id: 3 }])
  assert.equal(chat.busy.value, false)
})

test('首次发送连按回车只建一个会话、只发一次，保留阈值 0 和发送时选择的库', async () => {
  const creating = deferred()
  const requests = []
  const chat = useChatSessions({
    createSession: () => { requests.push('创建'); return creating.promise },
    sendMessage: async (id, data) => { requests.push([id, data.kb_ids, data.score_threshold]); return { id: 11 } },
  })
  chat.filter.value.score_threshold = 0
  const ids = [10]
  const first = chat.sendQuestion('郭靖是谁？', ids)
  ids.push(20)
  assert.equal(await chat.sendQuestion('郭靖是谁？', ids), false)
  creating.resolve({ id: 3, score_threshold: 0 })
  await first
  assert.deepEqual(requests, ['创建', [3, [10], 0]])
  assert.deepEqual(chat.messages.value, [{ id: 11 }])
})

test('创建会话失败后允许重新发送', async () => {
  const chat = useChatSessions({ createSession: async () => { throw new Error('请求失败') } })
  await assert.rejects(chat.sendQuestion('杨过是谁', [1]), /请求失败/)
  assert.equal(chat.busy.value, false)
  assert.equal(chat.generating.value, false)
})

test('模型返回时已切换会话，回复和加载提示都不出现在新会话', async () => {
  const pending = deferred()
  const chat = twoSessions({ sendMessage: () => pending.promise })
  await chat.selectSession(1)
  const sending = chat.sendQuestion('杨过是谁', [1])
  assert.equal(chat.generating.value, true)
  await chat.selectSession(2)
  assert.equal(chat.generating.value, false)
  pending.resolve({ id: 99 })
  await sending
  assert.deepEqual(chat.messages.value, [])
})

for (const includesNew of [false, true]) {
  test(`切回原会话后正在生成的消息只显示一次，历史包含新消息为 ${includesNew}`, async () => {
    const pending = deferred(), history = deferred()
    const api = { sendMessage: () => pending.promise, getMessages: async () => [] }
    const chat = useChatSessions(api)
    chat.sessions.value = [{ id: 1 }, { id: 2 }]
    await chat.selectSession(1)
    const sending = chat.sendQuestion('杨过是谁', [1])
    await chat.selectSession(2)
    api.getMessages = () => history.promise
    const reading = chat.selectSession(1)
    pending.resolve({ id: 9 })
    await sending
    history.resolve(includesNew ? [{ id: 8 }, { id: 9 }] : [{ id: 8 }])
    await reading
    assert.deepEqual(chat.messages.value, [{ id: 8 }, { id: 9 }])
  })
}

test('保存设置期间切换会话，设置只更新原会话', async () => {
  const pending = deferred()
  const chat = twoSessions({ updateSessionSettings: () => pending.promise })
  await chat.selectSession(1)
  const save = chat.saveSettings()
  await chat.selectSession(2)
  pending.resolve({ top_k: 12, score_threshold: 0 })
  assert.equal(await save, false)
  assert.deepEqual(chat.sessions.value.map(item => item.top_k), [12, 7])
  assert.equal(chat.filter.value.top_k, 7)
})

test('确认回滚之前切换会话，自动取消旧请求', async () => {
  const pending = deferred()
  const chat = twoSessions({ rollback: () => assert.fail('不应回滚') })
  await chat.selectSession(1)
  const rollback = chat.rollback(2, () => pending.promise)
  await chat.selectSession(2)
  pending.resolve(true)
  assert.equal(await rollback, false)
})

test('清空完成时保留其他会话内容', async () => {
  const pending = deferred()
  const chat = twoSessions({ clearMessages: () => pending.promise, getMessages: async id => [{ id }] })
  await chat.selectSession(1)
  const clearing = chat.clearContext()
  await chat.selectSession(2)
  pending.resolve()
  assert.equal(await clearing, false)
  assert.deepEqual(chat.messages.value, [{ id: 2 }])
})

test('答案在处理 Markdown 前转义 HTML，切换列表类型时闭合标签', () => {
  const html = renderAnswer('## **人物**\r\n- <b>黄蓉</b>\n1、`郭靖`\n\n【来源：甲&乙】')
  assert.ok(html.includes('<h4 class="md-h"><strong>人物</strong></h4>'))
  assert.ok(html.includes('<ul><li>&lt;b&gt;黄蓉&lt;/b&gt;</li></ul><ol><li><code>郭靖</code></li></ol>'))
  assert.ok(html.includes('【来源：甲&amp;乙】'))
  assert.equal(renderAnswer(''), '')
})

test('区分模型已采用、未调用和无效引用，保留零毫秒计时', () => {
  assert.equal(modelNote({ model_used: true, model_status: 'accepted' }), '')
  assert.equal(modelNote({ model_status: 'not_called' }), '')
  assert.match(modelNote({ model_status: 'invalid_citation' }), /引用无效/)
  assert.match(timingDetail({ timing_ms: { model: 0 } }), /模型调用 0 ms/)
  assert.match(modelDetail({ model_tokens: { input: 20, output: 6 } }), /输入 20 tokens，输出 6/)
})

test('真实调用次数与重试分开显示，兼容无次数的历史消息', () => {
  assert.equal(modelCalls(), '')
  assert.equal(modelCalls(0), '')
  assert.equal(modelCalls(1), '模型调用 1 次')
  assert.equal(modelCalls(2), '模型调用 2 次')
  assert.match(modelCalls(2, 'invalid_citation'), /2 次.*引用无效.*重试/)
  assert.match(modelCalls(3, 'unsupported_entity'), /3 次.*无依据的专名.*重试/)
  assert.doesNotMatch(modelCalls(2, 'internal-debug-payload'), /internal-debug-payload/)
})
