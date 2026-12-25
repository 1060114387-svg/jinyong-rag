<template>
  <div class="page">
    <div class="page-head">
      <button class="btn btn-primary" @click="openCreate">+ 新建用户</button>
    </div>
    <div class="card table-card">
      <table class="table">
        <thead>
          <tr><th>用户名</th><th>邮箱</th><th>部门</th><th>角色</th><th>状态</th><th>创建时间</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="u in list" :key="u.id">
            <td>{{ u.username }}</td>
            <td>{{ u.email || '—' }}</td>
            <td>{{ u.dept || '—' }}</td>
            <td><span class="badge badge-blue">{{ roleName(u.role_id) }}</span></td>
            <td><span :class="['badge', u.status === 1 ? 'badge-blue' : '']">{{ u.status === 1 ? '启用' : '禁用' }}</span></td>
            <td class="mono">{{ u.created_at?.slice(0, 19).replace('T', ' ') }}</td>
            <td class="actions">
              <button class="btn btn-link" @click="openEdit(u)">编辑</button>
              <button class="btn btn-link" @click="toggle(u)">{{ u.status === 1 ? '禁用' : '启用' }}</button>
              <button class="btn btn-link danger" @click="remove(u)" v-if="u.role_id !== 1">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <el-dialog v-model="dlg.visible" :title="dlg.id ? '编辑用户' : '新建用户'" width="460px">
      <div class="form">
        <div class="field"><label>用户名</label><input v-model="dlg.form.username" class="input" :disabled="!!dlg.id" /></div>
        <div class="field"><label>密码{{ dlg.id ? '（留空不修改）' : '' }}</label><input v-model="dlg.form.password" type="password" class="input" /></div>
        <div class="field"><label>邮箱</label><input v-model="dlg.form.email" class="input" /></div>
        <div class="field"><label>部门</label><input v-model="dlg.form.dept" class="input" /></div>
        <div class="field"><label>角色</label>
          <select v-model="dlg.form.role_id" class="input">
            <option v-for="role in roles" :key="role.id" :value="role.id">{{ role.name }}</option>
          </select>
        </div>
      </div>
      <template #footer>
        <button class="btn btn-ghost" @click="dlg.visible = false">取消</button>
        <button class="btn btn-primary" @click="save">保存</button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted, computed } from 'vue'
import { roleApi, userApi } from '@/api'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute } from 'vue-router'

const list = ref([])
const roles = ref([])
const dlg = reactive({
  visible: false,
  id: null,
  form: { username: '', password: '', email: '', dept: '', role_id: 3, status: 1 },
})

onMounted(load)
async function load() {
  const [users, roleItems] = await Promise.all([userApi.list(), userApi.roles().catch(() => roleApi.list())])
  list.value = users
  roles.value = roleItems
}

function roleName(id) {
  return roles.value.find((role) => role.id === id)?.name || '—'
}

function openCreate() {
  dlg.id = null
  dlg.form = { username: '', password: '', email: '', dept: '', role_id: 3, status: 1 }
  dlg.visible = true
}
function openEdit(u) {
  dlg.id = u.id
  dlg.form = { username: u.username, password: '', email: u.email, dept: u.dept, role_id: u.role_id, status: u.status }
  dlg.visible = true
}

async function save() {
  if (dlg.id) {
    const payload = { email: dlg.form.email, dept: dlg.form.dept, role_id: dlg.form.role_id }
    if (dlg.form.password) payload.password = dlg.form.password
    await userApi.update(dlg.id, payload)
  } else {
    if (!dlg.form.username || !dlg.form.password) {
      ElMessage.warning('请输入用户名和密码')
      return
    }
    await userApi.create(dlg.form)
  }
  ElMessage.success('保存成功')
  dlg.visible = false
  await load()
}

async function toggle(u) {
  await userApi.update(u.id, { status: u.status === 1 ? 0 : 1 })
  await load()
}

async function remove(u) {
  try {
    await ElMessageBox.confirm(`删除用户「${u.username}」？`, '确认', { type: 'warning' })
  } catch { return }
  await userApi.remove(u.id)
  ElMessage.success('已删除')
  await load()
}
</script>

<style scoped>
.page-head { display: flex; justify-content: flex-end; margin-bottom: var(--sp-6); }
.table-card { padding: 0; overflow: hidden; }
.table { width: 100%; border-collapse: collapse; font-size: 13px; }
.table th { text-align: left; padding: 12px var(--sp-4); background: var(--canvas-soft); color: var(--body); font-weight: 500; border-bottom: 1px solid var(--hairline); }
.table td { padding: 12px var(--sp-4); border-bottom: 1px solid var(--hairline); }
.mono { font-family: var(--font-mono); }
.actions { display: flex; gap: 2px; }
.actions .btn-link { padding: 0 6px; height: 26px; font-size: 12px; }
.danger { color: var(--error) !important; }
.form { display: flex; flex-direction: column; gap: var(--sp-3); }
.field { display: flex; flex-direction: column; gap: 6px; }
.field label { font-size: 13px; color: var(--body); }
</style>
