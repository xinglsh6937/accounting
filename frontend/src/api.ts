import axios from 'axios'

// 同源相对路径：开发期由 Vite 代理到后端，生产由 FastAPI 同源提供
const api = axios.create({ baseURL: '' })

export default api
