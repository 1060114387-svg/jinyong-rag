<template>
  <div class="page">
    <div class="page-head">
      <button class="btn btn-primary" @click="openCreate">+ 新建角色</button>
    </div>

    <div class="card table-card">
      <table class="table">
        <thead>
          <tr><th>角色名</th><th>描述</th><th>权限</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="role in roles" :key="role.id">
            <td>{{ role.name }}</td>
            <td>{{ role.description || '—' }}</td>
            <td>
              <div class="perm-list">
                <span v-if="role.permissions?.all" class="badge badge-blue">全部权限</span>
                <span v-for="key in enabledPermissions(role.permissions)" :key="key" class="badge">{{ permissionLabels[key] || key }}</span>
              </div>
            </td>
            <td class="actions">
              <button class="btn btn-link" @click="openEdit(role)">编辑</button>
              <button class="btn btn-link danger" @click="remove(role)" v-if="!defaultRole(role.id)">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <el-dialog v-model="dlg.visible" :title="dlg.id ? '编辑角色' : '新建角色'" width="560px">
      <div class="form">
        <div class="field"><label>角色名</label><input v-model="dlg.form.name" class="input" /></div>
        <div class="field"><label>描述</label><input v-model="dlg.form.description" class="input" /></div>
        <div class="field">
          <label>权限</label>
          <label class="check-row"><input type="checkbox" v-model="dlg.form.permissions.all" @change="onAllChanged" /> 全部权限</label>
          <div class="perm-grid" :class="{ disabled: dlg.form.permissions.all }">
            <label v-for="(label, key) in permissionLabels" :key="key" class="check-row">
              <input type="checkbox" v-model="dlg.form.permissions[key]" :disabled="dlg.form.permissions.all" /> {{ label }}
            </label>
          </div>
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
import { ref, reactive, onMounted } from 'vue'
import { roleApi } from '@/api'
import { ElMessage, ElMessageBox } from 'element-plus'

const roles = ref([])
const permissionLabels = ref({})
const dlg = reactive({
  visible: false,
  id: null,
  form: { name: '', description: '', permissions: {} },
})

onMounted(load)

async function load() {
  permissionLabels.value = await roleApi.permissions()
  roles.value = await roleApi.list()
}

function defaultRole(id) {
  return [1, 2, 3].includes(id)
}

function enabledPermissions(permissions = {}) {
  if (permissions.all) return []
  return Object.keys(permissions).filter((key) => permissions[key])
}

function openCreate() {
  dlg.id = null
  dlg.form = { name: '', description: '', permissions: {} }
  dlg.visible = true
}

function openEdit(role) {
  dlg.id = role.id
  dlg.form = {
    name: role.name,
    description: role.description,
    permissions: { ...(role.permissions || {}) },
  }
  dlg.visible = true
}

function onAllChanged() {
  if (dlg.form.permissions.all) {
    dlg.form.permissions = { all: true }
  }
}

function normalizedPermissions() {
  if (dlg.form.permissions.all) return { all: true }
  const picked = {}
  for (const key of Object.keys(permissionLabels.value)) {
    if (dlg.form.permissions[key]) picked[key] = true
  }
  return picked
}

async function save() {
  if (!dlg.form.name) {
    ElMessage.warning('请输入角色名')
    return
  }
  const payload = {
    name: dlg.form.name,
    description: dlg.form.description,
    permissions: normalizedPermissions(),
  }
  if (dlg.id) await roleApi.update(dlg.id, payload)
  else await roleApi.create(payload)
  ElMessage.success('保存成功')
  dlg.visible = false
  await load()
}

async function remove(role) {
  try {
    await ElMessageBox.confirm(`删除角色「${role.name}」？`, '确认', { type: 'warning' })
  } catch { return }
  await roleApi.remove(role.id)
  ElMessage.success('已删除')
  await load()
}
</script>

<style scoped>
.page-head { display: flex; justify-content: flex-end; margin-bottom: var(--sp-6); }
.table-card { padding: 0; overflow: hidden; }
.table { width: 100%; border-collapse: collapse; font-size: 13px; }
.table th { text-align: left; padding: 12px var(--sp-4); background: var(--canvas-soft); color: var(--body); font-weight: 500; border-bottom: 1px solid var(--hairline); }
.table td { padding: 12px var(--sp-4); border-bottom: 1px solid var(--hairline); vertical-align: top; }
.actions { display: flex; gap: 2px; }
.actions .btn-link { padding: 0 6px; height: 26px; font-size: 12px; }
.danger { color: var(--error) !important; }
.form { display: flex; flex-direction: column; gap: var(--sp-3); }
.field { display: flex; flex-direction: column; gap: 8px; }
.field label { font-size: 13px; color: var(--body); }
.perm-list { display: flex; flex-wrap: wrap; gap: 6px; max-width: 560px; }
.perm-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 14px; padding: 10px; border: 1px solid var(--hairline); border-radius: var(--radius-sm); }
.perm-grid.disabled { opacity: 0.55; }
.check-row { display: flex !important; flex-direction: row !important; align-items: center; gap: 8px !important; }
</style>
