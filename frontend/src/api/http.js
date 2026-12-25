import axios from 'axios'
import { ElMessage } from 'element-plus'

let authExpiredHandled = false

const http = axios.create({
  baseURL: '/api/v1',
  timeout: 60000,
})

// 请求拦截：带 token
http.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 响应拦截：统一处理 {code,msg,data}
http.interceptors.response.use(
  (resp) => {
    const data = resp.data
    if (data && typeof data === 'object' && 'code' in data) {
      if (data.code === 0) {
        return data.data
      }
      // 业务错误
      if (data.code === 401) {
        handleAuthExpired(data.msg)
        return Promise.reject(new Error(data.msg || '登录已过期'))
      }
      ElMessage.error(data.msg || '请求失败')
      return Promise.reject(new Error(data.msg || '请求失败'))
    }
    return data
  },
  (err) => {
    const status = err?.response?.status
    const msg = err?.response?.data?.msg || err.message || '网络错误'
    if (status === 401 || err?.response?.data?.code === 401) {
      handleAuthExpired(msg)
      return Promise.reject(err)
    }
    ElMessage.error(msg)
    return Promise.reject(err)
  }
)

function handleAuthExpired(msg = '登录已过期，请重新登录') {
  localStorage.removeItem('token')
  localStorage.removeItem('user')
  if (authExpiredHandled) return
  authExpiredHandled = true
  if (location.pathname !== '/login') {
    ElMessage.error(msg || '登录已过期，请重新登录')
    window.setTimeout(() => {
      location.replace('/login')
    }, 300)
  }
}

export default http
