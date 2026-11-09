/**
 * 应用入口。
 * 职责：创建 Vue 应用并依次装配 Pinia（全局登录态）、Vue Router（路由与守卫）、
 * Element Plus 组件库与全局样式，最后挂载到 index.html 的 #app 节点。
 * 被谁引用：index.html 通过 <script type="module" src="/src/main.js"> 引入，是前端唯一入口。
 */
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'
import router from './router'
import './styles.css'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.use(ElementPlus)
app.mount('#app')
