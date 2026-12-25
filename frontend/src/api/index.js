import http from './http'

// ===== 认证 =====
export const authApi = {
  login: (data) => http.post('/auth/login', data),
  register: (data) => http.post('/auth/register', data),
  logout: () => http.post('/auth/logout'),
  profile: () => http.get('/auth/profile'),
}

// ===== 角色 =====
export const roleApi = {
  list: () => http.get('/roles'),
  create: (data) => http.post('/roles', data),
  update: (id, data) => http.put(`/roles/${id}`, data),
  remove: (id) => http.delete(`/roles/${id}`),
  permissions: () => http.get('/roles/permissions'),
}

// ===== 用户 =====
export const userApi = {
  list: (params) => http.get('/users', { params }),
  create: (data) => http.post('/users', data),
  update: (id, data) => http.put(`/users/${id}`, data),
  remove: (id) => http.delete(`/users/${id}`),
  roles: () => http.get('/users/roles'),
  options: () => http.get('/users/options'),
}

// ===== 知识库 =====
export const kbApi = {
  list: (params) => http.get('/kb', { params }),
  get: (id) => http.get(`/kb/${id}`),
  create: (data) => http.post('/kb', data),
  update: (id, data) => http.put(`/kb/${id}`, data),
  remove: (id, physical = false) => http.delete(`/kb/${id}`, { params: { physical } }),
  clone: (id, data) => http.post(`/kb/${id}/clone`, data),
  access: (id) => http.get(`/kb/${id}/access`),
  setAccess: (id, data) => http.put(`/kb/${id}/access`, data),
}

// ===== 文档 =====
export const docApi = {
  list: (kbId, params) => http.get(`/documents/kb/${kbId}`, { params }),
  get: (id) => http.get(`/documents/${id}`),
  edit: (id, data) => http.put(`/documents/${id}`, data),
  remove: (id) => http.delete(`/documents/${id}`),
  removeBatch: (ids) => http.delete(`/documents/batch/${ids}`),
  regenerate: (id) => http.post(`/documents/${id}/regenerate`),
  task: (id) => http.get(`/documents/tasks/${id}`),
  vectors: (id, params) => http.get(`/documents/${id}/vectors`, { params }),
  dedupVectors: (id) => http.post(`/documents/${id}/vectors/dedup`),
  normalizeVectors: (id) => http.post(`/documents/${id}/vectors/normalize`),
  versions: (id) => http.get(`/documents/${id}/versions`),
  rollback: (docId, verId) => http.post(`/documents/${docId}/versions/${verId}/rollback`),
  splitPreview: (data) => http.post('/documents/split-preview', data),
  upload: (kbId, formData, onProgress) =>
    http.post(`/documents/kb/${kbId}/upload`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: onProgress,
    }),
}

// ===== 对话 =====
export const chatApi = {
  quickQuestions: () => http.get('/chat/quick-questions'),
  createSession: (data) => http.post('/chat/sessions', data),
  listSessions: () => http.get('/chat/sessions'),
  deleteSession: (id) => http.delete(`/chat/sessions/${id}`),
  getMessages: (sid) => http.get(`/chat/sessions/${sid}/messages`),
  clearMessages: (sid) => http.delete(`/chat/sessions/${sid}/messages`),
  updateSessionSettings: (sid, data) => http.put(`/chat/sessions/${sid}/settings`, data),
  sendMessage: (sid, data) => http.post(`/chat/sessions/${sid}/messages`, data),
  rollback: (sid, turn) => http.post(`/chat/sessions/${sid}/rollback/${turn}`),
}

// ===== 日志 =====
export const logApi = {
  list: (params) => http.get('/logs', { params }),
  get: (id) => http.get(`/logs/${id}`),
  export: (params) => http.get('/logs/export', { params, responseType: 'blob' }),
  analytics: () => http.get('/logs/analytics/overview'),
  cleanup: (params) => http.delete('/logs', { params }),
}

// ===== 系统 =====
export const systemApi = {
  models: () => http.get('/system/models'),
  addModel: (data) => http.post('/system/models', data),
  updateModel: (id, data) => http.put(`/system/models/${id}`, data),
  deleteModel: (id) => http.delete(`/system/models/${id}`),
  setDefaultModel: (id) => http.put(`/system/models/${id}/default`),
  scanModels: () => http.post('/system/models/scan'),
  params: () => http.get('/system/params'),
  updateParams: (data) => http.put('/system/params', data),
  reload: () => http.post('/system/reload'),
}
