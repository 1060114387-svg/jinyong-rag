<template>
  <div class="layout">
    <aside class="sidebar">
      <div class="logo">
        <span class="logo-icon">侠</span>
        <span class="logo-text">金庸武侠 RAG</span>
      </div>
      <nav class="nav">
        <router-link v-for="item in visibleMenu" :key="item.path" :to="item.path" class="nav-item">
          <span class="nav-icon">{{ item.icon }}</span>
          <span>{{ item.title }}</span>
        </router-link>
      </nav>
      <div class="sidebar-footer">
        <div class="user-box">
          <span class="avatar">{{ user.username?.[0]?.toUpperCase() || 'U' }}</span>
          <div class="user-meta">
            <div class="user-name">{{ user.username }}</div>
            <div class="user-role">{{ roleName }}</div>
          </div>
        </div>
        <button class="btn btn-ghost logout" @click="onLogout">退出</button>
      </div>
    </aside>

    <main class="main">
      <header class="topbar">
        <h2>{{ currentTitle }}</h2>
      </header>
      <div class="content">
        <router-view />
      </div>
    </main>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/api'

const route = useRoute()
const router = useRouter()

const user = computed(() => {
  try {
    return JSON.parse(localStorage.getItem('user') || '{}')
  } catch {
    return {}
  }
})

const roleName = computed(() => {
  const map = { 1: '超级管理员', 2: '知识库管理员', 3: '普通用户' }
  return map[user.value.role_id] || '用户'
})

const menu = [
  { path: '/chat', title: '对话机器人', icon: '问', roles: [1, 2, 3] },
  { path: '/kb', title: '知识库管理', icon: '库', roles: [1, 2] },
  { path: '/users', title: '用户管理', icon: '员', roles: [1] },
  { path: '/roles', title: '角色管理', icon: '权', roles: [1] },
  { path: '/logs', title: '对话日志', icon: '录', roles: [1, 2] },
  { path: '/system', title: '系统管理', icon: '设', roles: [1] },
]

const visibleMenu = computed(() => {
  const roleId = Number(user.value.role_id || 3)
  return menu.filter((item) => item.roles.includes(roleId))
})

const currentTitle = computed(() => route.meta.title || '')

async function onLogout() {
  try {
    await authApi.logout()
  } catch {}
  localStorage.removeItem('token')
  localStorage.removeItem('user')
  router.push('/login')
}
</script>

<style scoped>
.layout {
  display: flex;
  height: 100vh;
  height: 100dvh;
  background: var(--canvas-soft);
}
.sidebar {
  width: 232px;
  background: var(--canvas);
  border-right: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}
.logo {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--hairline);
  font-weight: 600;
  font-size: 15px;
}
.logo-icon {
  width: 30px;
  height: 30px;
  border: 1px solid var(--hairline);
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--canvas-soft);
  color: var(--ink);
  font-family: serif;
  font-size: 16px;
  font-weight: 700;
}
.logo-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav {
  flex: 1;
  padding: var(--sp-3) 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-height: 0;
  overflow-y: auto;
}
.nav-item {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 10px;
  border-radius: var(--radius-sm);
  color: var(--body);
  font-size: 14px;
  font-weight: 500;
  border: 1px solid transparent;
  transition: background 0.16s ease, border-color 0.16s ease, color 0.16s ease, transform 0.16s ease;
}
.nav-item:hover {
  background: var(--canvas-soft);
  color: var(--ink);
  border-color: var(--hairline);
}
.nav-item.router-link-active {
  background: var(--canvas);
  color: var(--ink);
  border-color: var(--ink);
  box-shadow: var(--shadow-sm);
}
.nav-icon {
  width: 24px;
  height: 24px;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--canvas-soft-2);
  color: var(--body);
  font-size: 12px;
  font-weight: 700;
  flex: 0 0 auto;
}
.nav-item.router-link-active .nav-icon {
  background: var(--ink);
  color: #fff;
}
.sidebar-footer {
  padding: var(--sp-3);
  border-top: 1px solid var(--hairline);
}
.user-box {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 6px;
  margin-bottom: 8px;
}
.avatar {
  width: 34px;
  height: 34px;
  border-radius: var(--radius-sm);
  background: var(--ink);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  font-size: 14px;
}
.user-name {
  font-size: 13px;
  font-weight: 500;
}
.user-role {
  font-size: 11px;
  color: var(--mute);
}
.logout {
  width: 100%;
  height: 32px;
  font-size: 13px;
}
.main {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #f7f7f7;
  min-width: 0;
}
.topbar {
  height: 56px;
  background: rgba(255, 255, 255, 0.9);
  border-bottom: 1px solid var(--hairline);
  padding: 0 var(--sp-8);
  display: flex;
  align-items: center;
  backdrop-filter: blur(10px);
}
.topbar h2 {
  font-size: 16px;
}
.content {
  flex: 1;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  padding: var(--sp-5, 20px) var(--sp-6);
}

@media (max-width: 900px) {
  .sidebar {
    width: 72px;
  }
  .logo-text,
  .nav-item span:last-child,
  .user-meta,
  .logout {
    display: none;
  }
  .logo {
    justify-content: center;
    padding: 14px 0;
  }
  .nav {
    padding: var(--sp-3);
  }
  .nav-item {
    justify-content: center;
  }
  .topbar {
    padding: 0 var(--sp-4);
  }
  .content {
    padding: var(--sp-3);
  }
}
</style>
