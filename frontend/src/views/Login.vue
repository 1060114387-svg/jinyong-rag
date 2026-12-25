<template>
  <div class="login-page">
    <div class="login-card">
      <div class="brand">
        <span class="logo">⚔️</span>
        <h1>金庸武侠 RAG 对话机器人</h1>
        <p class="sub">基于检索增强生成的知识问答平台</p>
      </div>

      <div class="mode-tabs" role="tablist">
        <button type="button" class="mode-tab" :class="{ active: mode === 'login' }" @click="switchMode('login')">登录</button>
        <button type="button" class="mode-tab" :class="{ active: mode === 'register' }" @click="switchMode('register')">注册账号</button>
      </div>

      <form v-if="mode === 'login'" @submit.prevent="onLogin" class="form">
        <div class="field">
          <label>用户名</label>
          <input v-model="loginForm.username" class="input" placeholder="请输入用户名" autofocus />
        </div>
        <div class="field">
          <label>密码</label>
          <input v-model="loginForm.password" type="password" class="input" placeholder="请输入密码" />
        </div>
        <button class="btn btn-primary login-btn" :disabled="loading">
          {{ loading ? '登录中…' : '登 录' }}
        </button>

      </form>

      <form v-else @submit.prevent="onRegister" class="form">
        <div class="field">
          <label>用户名</label>
          <input v-model="registerForm.username" class="input" placeholder="3-32 位中文、字母、数字或下划线" autofocus />
        </div>
        <div class="field">
          <label>密码</label>
          <input v-model="registerForm.password" type="password" class="input" placeholder="至少 6 位" />
        </div>
        <div class="field">
          <label>确认密码</label>
          <input v-model="registerForm.confirmPassword" type="password" class="input" placeholder="再次输入密码" />
        </div>
        <div class="field">
          <label>邮箱</label>
          <input v-model="registerForm.email" class="input" placeholder="可选" />
        </div>

        <button class="btn btn-primary login-btn" :disabled="loading">
          {{ loading ? '注册中…' : '注册并登录' }}
        </button>
        <p class="hint">注册后默认为普通用户权限</p>
      </form>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { authApi } from '@/api'
import { ElMessage } from 'element-plus'

const router = useRouter()
const loading = ref(false)
const mode = ref('login')
const loginForm = ref({ username: '', password: '' })
const registerForm = ref({ username: '', password: '', confirmPassword: '', email: '' })

function switchMode(nextMode) {
  mode.value = nextMode
}

function saveLogin(data) {
  localStorage.setItem('token', data.token)
  localStorage.setItem('user', JSON.stringify(data.user))
}

async function onLogin() {
  if (!loginForm.value.username || !loginForm.value.password) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  loading.value = true
  try {
    const data = await authApi.login(loginForm.value)
    saveLogin(data)
    ElMessage.success('登录成功')
    router.push('/chat')
  } finally {
    loading.value = false
  }
}

async function onRegister() {
  const payload = {
    username: registerForm.value.username.trim(),
    password: registerForm.value.password,
    email: registerForm.value.email.trim(),
  }
  if (!payload.username || !payload.password) {
    ElMessage.warning('请输入用户名和密码')
    return
  }
  if (payload.password !== registerForm.value.confirmPassword) {
    ElMessage.warning('两次输入的密码不一致')
    return
  }
  loading.value = true
  try {
    const data = await authApi.register(payload)
    saveLogin(data)
    ElMessage.success('注册成功')
    router.push('/chat')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--canvas-soft);
}
.login-card {
  width: 400px;
  background: var(--canvas);
  border: 1px solid var(--hairline);
  border-radius: var(--radius-lg);
  padding: var(--sp-10) var(--sp-8);
  box-shadow: var(--shadow-lg);
}
.brand {
  text-align: center;
  margin-bottom: var(--sp-6);
}
.logo {
  font-size: 40px;
}
.brand h1 {
  font-size: 20px;
  margin: var(--sp-3) 0 var(--sp-2);
}
.sub {
  color: var(--mute);
  font-size: 13px;
  margin: 0;
}
.mode-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  padding: 4px;
  margin-bottom: var(--sp-6);
  background: var(--canvas-soft-2);
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
}
.mode-tab {
  height: 32px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--body);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
.mode-tab.active {
  background: var(--canvas);
  color: var(--ink);
  box-shadow: var(--shadow-sm);
}
.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field label {
  font-size: 13px;
  font-weight: 500;
  color: var(--body);
}
.login-btn {
  width: 100%;
  height: 40px;
  margin-top: var(--sp-2);
}
.hint {
  text-align: center;
  color: var(--mute);
  font-size: 12px;
  margin: var(--sp-2) 0 0;
}
</style>