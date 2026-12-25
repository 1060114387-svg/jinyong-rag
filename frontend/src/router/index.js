import { createRouter, createWebHistory } from 'vue-router'
import { authApi } from '@/api'

const routes = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/Login.vue'),
    meta: { public: true },
  },
  {
    path: '/',
    component: () => import('@/views/Layout.vue'),
    redirect: '/chat',
    children: [
      {
        path: 'chat',
        name: 'Chat',
        component: () => import('@/views/Chat.vue'),
        meta: { title: '对话机器人', roles: [1, 2, 3] },
      },
      {
        path: 'kb',
        name: 'KnowledgeBases',
        component: () => import('@/views/KnowledgeBases.vue'),
        meta: { title: '知识库管理', roles: [1, 2] },
      },
      {
        path: 'kb/:id/documents',
        name: 'Documents',
        component: () => import('@/views/Documents.vue'),
        meta: { title: '文档管理', roles: [1, 2] },
      },
      {
        path: 'users',
        name: 'Users',
        component: () => import('@/views/Users.vue'),
        meta: { title: '用户管理', roles: [1] },
      },
      {
        path: 'roles',
        name: 'Roles',
        component: () => import('@/views/Roles.vue'),
        meta: { title: '角色管理', roles: [1] },
      },
      {
        path: 'logs',
        name: 'Logs',
        component: () => import('@/views/Logs.vue'),
        meta: { title: '对话日志', roles: [1, 2] },
      },
      {
        path: 'system',
        name: 'System',
        component: () => import('@/views/System.vue'),
        meta: { title: '系统管理', roles: [1] },
      },
    ],
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

let profileChecked = false
let profileChecking = null

function currentRoleId() {
  try {
    return Number(JSON.parse(localStorage.getItem('user') || '{}').role_id || 3)
  } catch {
    return 3
  }
}

router.beforeEach(async (to) => {
  const token = localStorage.getItem('token')
  if (!to.meta.public && !token) {
    return '/login'
  }
  if (!to.meta.public && token && !profileChecked) {
    try {
      profileChecking ||= authApi.profile()
      const profile = await profileChecking
      localStorage.setItem('user', JSON.stringify(profile))
      profileChecked = true
    } catch {
      profileChecked = false
      profileChecking = null
      localStorage.removeItem('token')
      localStorage.removeItem('user')
      return '/login'
    }
  }
  if (!to.meta.public && to.meta.roles?.length && !to.meta.roles.includes(currentRoleId())) {
    return '/chat'
  }
})

export default router