<template>
  <div class="page">
    <div class="page-head">
      <div class="search">
        <input v-model="filter.name" class="input" placeholder="按名称搜索" @keyup.enter="load" />
        <input v-model="filter.dept" class="input" placeholder="按部门搜索" @keyup.enter="load" />
        <input v-model="filter.created_start" class="input date-input" type="date" title="创建开始" />
        <input v-model="filter.created_end" class="input date-input" type="date" title="创建结束" />
        <button class="btn btn-ghost" @click="load">查询</button>
      </div>
      <button class="btn btn-primary" @click="openCreate">+ 新建知识库</button>
    </div>

    <div class="grid">
      <div v-for="kb in list" :key="kb.id" class="card kb-card">
        <div class="kb-head">
          <h3>{{ kb.name }}</h3>
          <span class="badge" v-if="kb.status === 1">正常</span>
        </div>
        <p class="kb-desc">{{ kb.description || '—' }}</p>
        <div class="kb-meta">
          <span>📄 {{ kb.doc_count }} 文档</span>
          <span>🔢 {{ kb.vec_count }} 向量</span>
        </div>
        <div class="kb-meta">
          <span>部门：{{ kb.dept || '—' }}</span>
          <span>负责人：{{ kb.owner || '—' }}</span>
        </div>
        <div class="kb-meta">
          <span>创建：{{ kb.created_at ? kb.created_at.slice(0, 19).replace('T', ' ') : '—' }}</span>
          <span>状态：{{ kb.status === 1 ? '正常' : '已删除' }}</span>
        </div>
        <div class="kb-meta mono">{{ kb.embedding_model }}</div>
        <div class="kb-actions">
          <button class="btn btn-link" @click="$router.push(`/kb/${kb.id}/documents`)">管理文档</button>
          <button class="btn btn-link" @click="openEdit(kb)">编辑</button>
          <button class="btn btn-link" @click="openClone(kb)">克隆</button>
          <button class="btn btn-link" @click="openAccess(kb)">授权</button>
          <button class="btn btn-link danger" @click="remove(kb)">删除</button>
        </div>
      </div>
      <div v-if="!list.length" class="empty-state">暂无知识库，点击右上角新建</div>
    </div>

    <!-- 新建/编辑 弹窗 -->
      <el-dialog v-model="dlg.visible" :title="dlg.title" width="460px">
      <div class="form">
        <div class="field">
          <label>名称</label>
          <input v-model="dlg.form.name" class="input" />
        </div>
        <div class="field">
          <label>描述</label>
          <textarea v-model="dlg.form.description" class="input" rows="2"></textarea>
        </div>
        <div class="field">
          <label>所属部门</label>
          <input v-model="dlg.form.dept" class="input" />
        </div>
        <div class="field">
          <label>负责人</label>
          <input v-model="dlg.form.owner" class="input" />
        </div>
        <div class="field">
          <label>Embedding 模型</label>
          <input v-model="dlg.form.embedding_model" class="input" placeholder="留空使用默认 Embedding 模型" />
        </div>
      </div>
      <template #footer>
        <button class="btn btn-ghost" @click="dlg.visible = false">取消</button>
        <button class="btn btn-primary" @click="save">保存</button>
      </template>
    </el-dialog>


    <el-dialog v-model="accessDlg.visible" title="知识库授权" width="680px">
      <div class="access-head">
        <strong>{{ accessDlg.kb?.name }}</strong>
        <span>给普通用户或自定义角色用户分配指定知识库的读写权限。</span>
      </div>
      <table class="table access-table">
        <thead><tr><th>用户</th><th>部门</th><th>可读</th><th>可写</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="u in accessDlg.users" :key="u.id">
            <td>{{ u.username }}</td>
            <td>{{ u.dept || '—' }}</td>
            <td><input type="checkbox" v-model="accessState[u.id].can_read" /></td>
            <td><input type="checkbox" v-model="accessState[u.id].can_write" /></td>
            <td><button class="btn btn-link" @click="saveAccess(u)">保存</button></td>
          </tr>
        </tbody>
      </table>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { kbApi, userApi } from '@/api'
import { ElMessage, ElMessageBox } from 'element-plus'

const list = ref([])
const accessState = reactive({})
const filter = reactive({ name: '', dept: '', created_start: '', created_end: '' })
const accessDlg = reactive({ visible: false, kb: null, users: [] })

const dlg = reactive({
  visible: false,
  title: '',
  mode: 'create',
  id: null,
  cloneFrom: null,
  form: { name: '', description: '', dept: '', owner: '', embedding_model: '' },
})

onMounted(load)

async function load() {
  list.value = await kbApi.list({ name: filter.name, dept: filter.dept, created_start: filter.created_start || undefined, created_end: filter.created_end || undefined })
}

function openCreate() {
  dlg.title = '新建知识库'
  dlg.mode = 'create'
  dlg.id = null
  dlg.cloneFrom = null
  dlg.form = { name: '', description: '', dept: '', owner: '', embedding_model: '' }
  dlg.visible = true
}

function openEdit(kb) {
  dlg.title = '编辑知识库'
  dlg.mode = 'edit'
  dlg.id = kb.id
  dlg.cloneFrom = null
  dlg.form = { name: kb.name, description: kb.description, dept: kb.dept, owner: kb.owner, embedding_model: kb.embedding_model }
  dlg.visible = true
}

function openClone(kb) {
  dlg.title = '克隆知识库'
  dlg.mode = 'clone'
  dlg.id = null
  dlg.cloneFrom = kb.id
  dlg.form = { name: kb.name + '_副本', description: kb.description, dept: kb.dept, owner: kb.owner, embedding_model: kb.embedding_model }
  dlg.visible = true
}


async function openAccess(kb) {
  accessDlg.visible = true
  accessDlg.kb = kb
  const [users, rows] = await Promise.all([userApi.options(), kbApi.access(kb.id)])
  accessDlg.users = users.filter((u) => u.role_id !== 1)
  for (const key of Object.keys(accessState)) delete accessState[key]
  for (const u of accessDlg.users) {
    const row = rows.find((item) => item.user_id === u.id)
    accessState[u.id] = { can_read: !!row?.can_read, can_write: !!row?.can_write }
  }
}

async function saveAccess(user) {
  const state = accessState[user.id] || { can_read: false, can_write: false }
  await kbApi.setAccess(accessDlg.kb.id, {
    user_id: user.id,
    can_read: !!state.can_read || !!state.can_write,
    can_write: !!state.can_write,
  })
  ElMessage.success('授权已保存')
}

async function save() {
  if (!dlg.form.name) {
    ElMessage.warning('请输入名称')
    return
  }
  if (dlg.mode === 'create') {
    await kbApi.create(dlg.form)
  } else if (dlg.mode === 'edit') {
    await kbApi.update(dlg.id, dlg.form)
  } else if (dlg.mode === 'clone') {
    await kbApi.clone(dlg.cloneFrom, dlg.form)
  }
  ElMessage.success('保存成功')
  dlg.visible = false
  await load()
}

async function remove(kb) {
  try {
    await ElMessageBox.confirm(
      `确定删除知识库「${kb.name}」？若含文档需物理删除（清空向量）。`,
      '删除确认',
      { type: 'warning' }
    )
  } catch {
    return
  }
  // 先尝试逻辑删除，失败则物理删除
  try {
    await kbApi.remove(kb.id, false)
  } catch {
    await kbApi.remove(kb.id, true)
  }
  ElMessage.success('已删除')
  await load()
}
</script>

<style scoped>
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--sp-6);
}
.search {
  display: flex;
  gap: var(--sp-2);
}
.search .input {
  width: 180px;
}
.search .date-input {
  width: 150px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: var(--sp-4);
}
.kb-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}
.kb-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.kb-head h3 {
  font-size: 16px;
}
.kb-desc {
  color: var(--body);
  font-size: 13px;
  margin: 0;
  min-height: 20px;
}
.kb-meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--mute);
}
.kb-meta.mono {
  font-family: var(--font-mono);
  font-size: 11px;
}
.kb-actions {
  display: flex;
  gap: 4px;
  margin-top: var(--sp-2);
  border-top: 1px solid var(--hairline);
  padding-top: var(--sp-2);
}
.kb-actions .btn-link {
  padding: 0 8px;
  height: 28px;
  font-size: 13px;
}
.danger {
  color: var(--error) !important;
}
.empty-state {
  grid-column: 1 / -1;
  text-align: center;
  color: var(--mute);
  padding: var(--sp-10);
}
.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field label {
  font-size: 13px;
  color: var(--body);
}

.access-head { display: flex; flex-direction: column; gap: 4px; margin-bottom: var(--sp-3); font-size: 13px; color: var(--body); }
.access-head strong { color: var(--ink); font-size: 15px; }
.access-table { border: 1px solid var(--hairline); }
.access-table input { width: 16px; height: 16px; }
</style>
