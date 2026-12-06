<!--
  页面：AI 运动教练（Assistant）。
  路由：/assistant（需要登录，见 router.js）。
  依赖接口：Python Agent 服务的 /agent/* 接口（经网关转发，开发环境由 vite.config.js 代理）：
  - GET  /agent/conversations?limit=50            会话列表
  - GET  /agent/conversations/{id}/messages       历史消息
  - PATCH/DELETE /agent/conversations/{id}        重命名 / 删除会话
  - POST /agent/conversations/{id}/archive        归档会话（后台异步写入对象存储）
  - POST /agent/chat/stream                       流式对话（SSE）
  - GET/DELETE /agent/memories                    长期记忆查询与删除
  说明：这些接口不使用 request.js（需要直读流），而是用 fetch + 手动携带 token。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">AI 运动教练</h2>
        <div style="color: #64748b">可以查积分、排名、运动记录，也可以问训练和规则</div>
      </div>
      <div class="toolbar-actions">
        <el-button plain size="small" @click="openMemories">记忆</el-button>
        <el-tag type="success" effect="plain">只读 Agent</el-tag>
      </div>
    </div>

    <div class="chat-layout">
      <aside class="conv-sidebar">
        <el-button type="success" style="width: 100%" @click="newChat">+ 新对话</el-button>
        <div v-loading="loadingList" class="conv-list">
          <div
            v-for="conv in conversations"
            :key="conv.id"
            :class="['conv-item', { active: conv.id === activeId }]"
            role="button"
            tabindex="0"
            :aria-label="`打开会话：${conv.title}`"
            @click="openConversation(conv.id)"
            @keyup.enter="openConversation(conv.id)"
            @keyup.space.prevent="openConversation(conv.id)"
          >
            <div class="conv-title">{{ conv.title }}</div>
            <div class="conv-meta">
              {{ formatTime(conv.lastMessageAt) }}
              <span v-if="conv.messageCount">· {{ conv.messageCount }} 条</span>
            </div>
            <div class="conv-actions">
              <el-button link size="small" @click.stop="renameConversation(conv)">改名</el-button>
              <el-button link size="small" @click.stop="archiveConversation(conv)">归档</el-button>
              <el-button link type="danger" size="small" @click.stop="removeConversation(conv)">删除</el-button>
            </div>
          </div>
          <div v-if="!loadingList && !conversations.length" class="conv-empty">还没有会话</div>
        </div>
      </aside>

      <div class="page-card chat-card">
        <div ref="scrollRef" class="messages">
          <div v-if="!messages.length" class="welcome">
            <div class="welcome-title">你好，我是悦动 AI 教练</div>
            <div class="welcome-sub">试试问我：</div>
            <div class="suggestions">
              <el-button
                v-for="q in suggestions"
                :key="q"
                plain
                size="small"
                @click="ask(q)"
              >
                {{ q }}
              </el-button>
            </div>
          </div>

          <div v-for="(msg, index) in messages" :key="index" :class="['message-row', msg.role]">
            <div class="bubble">
              <div v-if="msg.content" class="bubble-content" v-html="renderMarkdown(msg.content)"></div>
              <div v-else-if="loading" class="think">正在查询数据并思考...</div>
              <el-collapse v-if="msg.steps?.length" class="steps">
                <el-collapse-item :title="`工具调用 ${msg.steps.length} 次`">
                  <div v-for="(step, i) in msg.steps" :key="i" class="step">
                    <div class="step-name">{{ step.tool }}</div>
                    <pre>{{ pretty(step) }}</pre>
                  </div>
                </el-collapse-item>
              </el-collapse>
            </div>
          </div>
        </div>

        <div class="composer">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="问我：我今天的积分和排名？"
            @keyup.ctrl.enter="send"
          />
          <el-button type="success" :loading="loading" @click="send">发送</el-button>
        </div>
        <div class="hint">
          Ctrl + Enter 发送。对话会自动保存，可在左侧切换历史。Agent 只读查询，不会修改你的业务数据。
        </div>
      </div>
    </div>

    <el-drawer v-model="memoryDrawer" title="AI 记忆" size="380px">
      <div v-loading="loadingMemories" class="memory-panel">
        <div class="memory-hint">
          这些是系统从历史对话中提炼的稳定信息，可能不完整；可以随时删除。
        </div>
        <!-- 自然语言查找待忘记忆：后端只返回候选，确认后才调用 DELETE -->
        <div class="memory-forget">
          <el-input
            v-model="forgetQuery"
            size="small"
            clearable
            placeholder="描述要忘掉的记忆，如：膝盖受伤"
            @keyup.enter="previewForget"
          />
          <el-button size="small" :loading="previewingForget" @click="previewForget">查找</el-button>
        </div>
        <div v-if="forgetCandidates.length" class="memory-candidates">
          <div class="memory-hint">找到以下候选，请确认要忘掉哪一条：</div>
          <div v-for="item in forgetCandidates" :key="item.id" class="memory-item">
            <div class="memory-head">
              <el-tag size="small" effect="plain">{{ item.strategy }}</el-tag>
              <el-button link type="danger" size="small" @click="removeCandidate(item)">删除</el-button>
            </div>
            <div class="memory-value">{{ item.value }}</div>
            <div class="memory-meta">
              {{ memoryTypeLabel(item.memory_type) }} · 匹配 {{ Math.round(item.score * 100) }}%
            </div>
          </div>
        </div>
        <div v-if="!loadingMemories && !memories.length" class="memory-empty">
          还没有记住任何长期信息
        </div>
        <div v-for="item in memories" :key="item.id" class="memory-item">
          <div class="memory-head">
            <el-tag size="small" effect="plain">{{ memoryTypeLabel(item.type) }}</el-tag>
            <el-button link type="danger" size="small" @click="removeMemory(item)">删除</el-button>
          </div>
          <div class="memory-value">{{ item.value }}</div>
          <div class="memory-meta">
            {{ formatTime(item.validFrom) }}
            <span v-if="item.confidence"> · 置信度 {{ Math.round(item.confidence * 100) }}%</span>
            <span v-if="item.expiresAt"> · 到期 {{ formatTime(item.expiresAt) }}</span>
            <span v-if="item.key"> · {{ item.key }}</span>
          </div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
// AI 教练组件职责：左侧会话列表（切换/重命名/归档/删除），右侧流式对话，
// 并可从抽屉查看、删除后端提炼的长期记忆。
// 关键状态：messages（当前渲染的消息数组，assistant 消息的 content 随 SSE 增量追加）、
// conversations/activeId（会话列表与当前会话）、loading（生成中）、
// controller（当前流式请求的 AbortController，用于切换会话时中断）、
// memories/memoryDrawer（记忆抽屉）、suggestions（欢迎页示例问题）。
import { nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useAuthStore } from '../store'

const auth = useAuthStore()
const router = useRouter()
const input = ref('')
const loading = ref(false)
const loadingList = ref(false)
const loadingMessages = ref(false)
const messages = ref([])
const conversations = ref([])
const activeId = ref(null)
const memoryDrawer = ref(false)
const memories = ref([])
const loadingMemories = ref(false)
const forgetQuery = ref('')
const forgetCandidates = ref([])
const previewingForget = ref(false)
const scrollRef = ref(null)
// 当前流式请求的控制器；切换会话或新建对话时调用 abort 中断旧请求
let controller = null
const suggestions = [
  '我今天的积分和排名是多少？',
  '我这周跑了多少次、总距离多少？',
  '积分规则是什么？',
  '给我一个下周训练建议'
]

// 把 Markdown 渲染为 HTML 并用 DOMPurify 过滤，避免富文本注入（配合 v-html 使用）
function renderMarkdown(text) {
  return DOMPurify.sanitize(marked.parse(text || ''))
}

// 工具调用详情格式化：只保留入参与结果，按 2 空格缩进展示
function pretty(step) {
  return JSON.stringify({ arguments: step.arguments, result: step.result }, null, 2)
}

// 记忆类型中文映射（preference 偏好 / constraint 限制 / goal 目标 / profile 画像）
function memoryTypeLabel(type) {
  return {
    preference: '偏好',
    constraint: '限制',
    goal: '目标',
    profile: '画像'
  }[type] || type || '记忆'
}

// 加载长期记忆列表（最多 100 条），失败时提示错误
async function loadMemories() {
  loadingMemories.value = true
  try {
    const response = await agentFetch('/agent/memories?limit=100')
    if (!response.ok) throw new Error('加载记忆失败')
    const body = await response.json()
    memories.value = body.memories || []
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingMemories.value = false
  }
}

// 打开记忆抽屉并加载数据；同时清空上一次的 forget 搜索结果
async function openMemories() {
  memoryDrawer.value = true
  forgetQuery.value = ''
  forgetCandidates.value = []
  await loadMemories()
}

// 自然语言预览待忘记忆：后端只返回候选，不直接删除
async function previewForget() {
  const query = forgetQuery.value.trim()
  if (!query) return
  previewingForget.value = true
  try {
    const response = await agentFetch('/agent/memories/forget-preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query })
    })
    if (!response.ok) throw new Error('查找待忘记忆失败')
    const body = await response.json()
    forgetCandidates.value = body.candidates || []
    if (!forgetCandidates.value.length) ElMessage.info('没有找到匹配的记忆')
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    previewingForget.value = false
  }
}

// 确认删除候选记忆：仍走 DELETE /agent/memories/{id}，删除后同时刷新列表和候选
async function removeCandidate(item) {
  try {
    await ElMessageBox.confirm('删除后这条信息不会再被 AI 使用，确定吗？', '删除记忆', {
      type: 'warning'
    })
    const response = await agentFetch(`/agent/memories/${item.id}`, { method: 'DELETE' })
    if (!response.ok) throw new Error('删除记忆失败')
    memories.value = memories.value.filter((memory) => memory.id !== item.id)
    forgetCandidates.value = forgetCandidates.value.filter((memory) => memory.id !== item.id)
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

// 删除单条记忆：二次确认后调用 DELETE 接口；用户点取消（'cancel'）时静默忽略
async function removeMemory(item) {
  try {
    await ElMessageBox.confirm('删除后这条信息不会再被 AI 使用，确定吗？', '删除记忆', {
      type: 'warning'
    })
    const response = await agentFetch(`/agent/memories/${item.id}`, { method: 'DELETE' })
    if (!response.ok) throw new Error('删除记忆失败')
    memories.value = memories.value.filter((memory) => memory.id !== item.id)
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

// 时间格式化：把后端时间转成本地「月-日 时:分」，空值或非法时间返回空串
function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  })
}

// 滚动消息区到底部：等 DOM 更新（nextTick）后再设置 scrollTop，保证新内容可见
async function scrollBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

// 组装请求头：合入调用方自定义头，并统一附加 Bearer Token
function authHeaders(extra = {}) {
  return {
    ...extra,
    Authorization: `Bearer ${auth.token}`
  }
}

// Agent 接口统一封装：自动带 token；遇到 401 说明登录失效，
// 清空登录态并跳转登录页，同时抛出异常交由调用方提示。
// 返回原始 Response（调用方自行判断状态码或读取流式 body）。
async function agentFetch(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: authHeaders(options.headers || {})
  })
  if (response.status === 401) {
    auth.logout()
    router.push('/login')
    throw new Error('登录已失效，请重新登录')
  }
  return response
}

// 加载最近 50 条会话，用于左侧列表
async function loadConversations() {
  loadingList.value = true
  try {
    const response = await agentFetch('/agent/conversations?limit=50')
    if (!response.ok) throw new Error('加载会话列表失败')
    const body = await response.json()
    conversations.value = body.conversations || []
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingList.value = false
  }
}

// 中断正在进行的流式请求（如果有），并复位 loading
function abortStream() {
  if (controller) {
    controller.abort()
    controller = null
  }
  loading.value = false
}

// 新建对话：中断旧请求，清空当前会话 id 与消息；首次发送时后端才会真正建会话
function newChat() {
  abortStream()
  activeId.value = null
  messages.value = []
}

// 切换会话：中断旧请求，加载该会话最近 100 条历史消息，
// 并把后端字段映射为渲染所需结构（steps 用于展示工具调用折叠面板）。
// 同一会话重复点击直接返回，避免重复请求。
async function openConversation(id) {
  if (id === activeId.value) return
  abortStream()
  activeId.value = id
  messages.value = []
  loadingMessages.value = true
  try {
    const response = await agentFetch(`/agent/conversations/${id}/messages?limit=100`)
    if (response.status === 404) throw new Error('会话不存在')
    if (!response.ok) throw new Error('加载历史消息失败')
    const body = await response.json()
    messages.value = (body.messages || []).map((item) => ({
      id: item.id,
      role: item.role,
      content: item.content,
      status: item.status,
      steps: item.steps || []
    }))
    await scrollBottom()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingMessages.value = false
  }
}

// 重命名会话：弹窗输入新标题（校验非空）后 PATCH 提交，成功后刷新左侧列表
async function renameConversation(conv) {
  try {
    const { value } = await ElMessageBox.prompt('输入新的会话名称', '重命名', {
      inputValue: conv.title,
      inputValidator: (text) => !!text?.trim() || '名称不能为空'
    })
    const response = await agentFetch(`/agent/conversations/${conv.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: value.trim() })
    })
    if (!response.ok) throw new Error('重命名失败')
    await loadConversations()
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

// 归档会话：提交后由后台异步写入对象存储，前端只提示结果，不立即移除列表项
async function archiveConversation(conv) {
  try {
    const response = await agentFetch(`/agent/conversations/${conv.id}/archive`, { method: 'POST' })
    if (!response.ok) throw new Error('提交归档失败')
    ElMessage.success('已提交归档，后台会异步写入对象存储')
  } catch (e) {
    ElMessage.error(e.message)
  }
}

// 删除会话：确认后 DELETE；若删除的是当前会话则回到新建状态，最后刷新列表
async function removeConversation(conv) {
  try {
    await ElMessageBox.confirm(`确定删除会话「${conv.title}」吗？`, '删除会话', {
      type: 'warning'
    })
    const response = await agentFetch(`/agent/conversations/${conv.id}`, { method: 'DELETE' })
    if (!response.ok) throw new Error('删除失败')
    if (activeId.value === conv.id) newChat()
    await loadConversations()
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

// 解析一个 SSE 事件块并更新到消息对象 msg 上。
// SSE 规则：每个事件块由若干行组成，"event:" 指定事件名（缺省 message），
// 所有 "data:" 行按顺序以换行拼接后再按 JSON 解析；兼容 CRLF 行尾。
// 事件含义：
//   start  会话开始，返回 conversation_id（新会话时回填 activeId）
//   delta  增量文本，追加到 msg.content 实现逐字渲染
//   tool   工具调用，记录工具名与入参，渲染成折叠面板
//   done   结束，用最终 answer 覆盖内容并回填 steps，刷新会话列表与记忆
//   error  服务端错误，抛出异常由 send 的 catch 统一提示
function handleEvent(raw, msg) {
  let eventName = 'message'
  const dataLines = []
  for (const line of raw.split('\n')) {
    // 去掉行尾 \r，兼容 Windows 换行
    const text = line.replace(/\r$/, '')
    if (text.startsWith('event:')) {
      eventName = text.slice(6).trim()
    } else if (text.startsWith('data:')) {
      dataLines.push(text.slice(5).trimStart())
    }
  }
  if (!dataLines.length) return
  let data
  try {
    data = JSON.parse(dataLines.join('\n'))
  } catch {
    // 非 JSON 数据（如注释行或心跳）直接忽略
    return
  }
  if (eventName === 'start') {
    if (data.conversation_id) activeId.value = data.conversation_id
  } else if (eventName === 'delta') {
    msg.content += data.content || ''
  } else if (eventName === 'tool') {
    msg.steps.push({ tool: data.tool, arguments: data.arguments })
  } else if (eventName === 'done') {
    msg.content = data.answer || msg.content
    msg.steps = data.steps || msg.steps
    msg.finished = true
    if (data.conversation_id) activeId.value = data.conversation_id
    void loadConversations()
    if (memoryDrawer.value) void loadMemories()
  } else if (eventName === 'error') {
    throw new Error(data.message || 'Agent 调用失败')
  }
}

// 点击示例问题：填入输入框并直接发送
async function ask(text) {
  input.value = text
  await send()
}

// 发送消息并读取 SSE 流：
// 1. 先本地插入用户消息与一条空的 assistant 消息（占位气泡，边收边填）；
// 2. POST /agent/chat/stream，带上会话 id 与客户端消息幂等号 client_message_id；
// 3. 用 ReadableStream 逐块读取并用 TextDecoder 解码，按空行（\r?\n\r?\n）切分出事件块交给 handleEvent；
// 4. 结束时处理残留 buffer；被中断（AbortError）或异常时给占位消息兜底文案。
async function send() {
  const text = input.value.trim()
  if (!text || loading.value) return
  messages.value.push({ role: 'user', content: text })
  messages.value.push({ role: 'assistant', content: '', steps: [] })
  const reply = messages.value[messages.value.length - 1]
  input.value = ''
  loading.value = true
  await scrollBottom()
  controller = new AbortController()
  // 保存本次请求的控制器引用，finally 中据此判断是否已被新请求替换
  const current = controller
  // 客户端消息幂等号：优先用 crypto.randomUUID，旧浏览器降级为时间戳 + 随机串
  const clientMessageId =
    crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`

  try {
    const response = await agentFetch('/agent/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: current.signal,
      body: JSON.stringify({
        message: text,
        conversation_id: activeId.value || undefined,
        client_message_id: clientMessageId
      })
    })
    if (!response.ok) {
      // 非 2xx：尽量解析后端 detail/msg 作为错误文案，解析失败则用默认文案
      let detail = 'Agent 调用失败'
      try {
        const body = await response.json()
        detail = body.detail || body.msg || detail
      } catch {
        /* 非 JSON 错误响应 */
      }
      throw new Error(detail)
    }
    if (!response.body) {
      throw new Error('当前浏览器不支持流式响应')
    }

    // 流式读取：value 是字节分片，可能把一行/一个事件切成多段，因此用 buffer 累积再按空行切分
    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let match
      while ((match = /\r?\n\r?\n/.exec(buffer))) {
        const raw = buffer.slice(0, match.index)
        buffer = buffer.slice(match.index + match[0].length)
        handleEvent(raw, reply)
      }
      await scrollBottom()
    }
    // 流结束后可能还有末尾未以空行结尾的残留事件
    if (buffer.trim()) {
      handleEvent(buffer, reply)
    }
    // 整个流程没有任何正文时给一个兜底提示
    if (!reply.finished && !reply.content) {
      reply.content = '暂时没有得到有效回答。'
    }
  } catch (e) {
    if (e.name === 'AbortError') {
      // 主动中断（切换会话/新建对话）：仅在没有内容时补提示，不弹错误
      if (!reply.content) reply.content = '（已停止生成）'
    } else {
      ElMessage.error(e.message)
      if (!reply.content) {
        reply.content = `抱歉，暂时无法完成：${e.message}`
      }
    }
  } finally {
    // 仅当控制器仍是本次请求时才清空，避免误清后续请求的控制器
    if (controller === current) {
      controller = null
    }
    loading.value = false
    await scrollBottom()
  }
}

// 初始化：加载会话列表并自动打开最近一条会话（没有会话则停留在欢迎页）
onMounted(async () => {
  await loadConversations()
  if (conversations.value.length) {
    await openConversation(conversations.value[0].id)
  }
})
</script>

<style scoped>
.toolbar-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.memory-panel {
  min-height: 120px;
}

.memory-hint {
  color: #64748b;
  font-size: 13px;
  line-height: 1.6;
  margin-bottom: 14px;
}

.memory-forget {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}

.memory-candidates {
  margin-bottom: 14px;
}

.memory-empty {
  padding: 32px 0;
  text-align: center;
  color: #94a3b8;
  font-size: 13px;
}

.memory-item {
  padding: 12px;
  margin-bottom: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.memory-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.memory-value {
  color: #1e293b;
  font-size: 13px;
  line-height: 1.6;
  word-break: break-word;
}

.memory-meta {
  margin-top: 6px;
  color: #94a3b8;
  font-size: 12px;
}

.chat-layout {
  display: flex;
  gap: 16px;
  align-items: stretch;
}

.conv-sidebar {
  width: 240px;
  flex: none;
  display: flex;
  flex-direction: column;
  height: calc(100vh - 180px);
  min-height: 480px;
  padding: 12px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  box-shadow: 0 8px 26px rgba(15, 23, 42, 0.05);
}

.conv-list {
  flex: 1;
  overflow-y: auto;
  margin-top: 10px;
}

.conv-item {
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 10px;
  cursor: pointer;
  margin-bottom: 4px;
}

.conv-item:hover {
  background: #f8fafc;
}

.conv-item.active {
  background: #ecfdf5;
  border-color: #86efac;
}

.conv-title {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-meta {
  margin-top: 4px;
  color: #94a3b8;
  font-size: 12px;
}

.conv-actions {
  display: flex;
  gap: 6px;
  margin-top: 4px;
  opacity: 0;
  transition: opacity 0.15s;
}

.conv-item:hover .conv-actions {
  opacity: 1;
}

.conv-empty {
  padding: 24px 0;
  color: #94a3b8;
  font-size: 13px;
  text-align: center;
}

.chat-card {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  height: calc(100vh - 180px);
  min-height: 480px;
}

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 8px 6px 16px;
}

.welcome {
  padding: 28px 10px;
  color: #334155;
}

.welcome-title {
  font-size: 22px;
  font-weight: 800;
  margin-bottom: 10px;
}

.welcome-sub {
  color: #64748b;
  margin-bottom: 12px;
}

.suggestions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.message-row {
  display: flex;
  margin-bottom: 14px;
}

.message-row.user {
  justify-content: flex-end;
}

.bubble {
  max-width: 78%;
  border-radius: 14px;
  padding: 12px 14px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.message-row.user .bubble {
  background: #22c55e;
  color: #fff;
  border-bottom-right-radius: 4px;
}

.message-row.assistant .bubble {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-bottom-left-radius: 4px;
}

.think {
  color: #64748b;
}

.bubble-content {
  white-space: normal;
}

.bubble-content :deep(p) {
  margin: 6px 0;
}

.bubble-content :deep(ul),
.bubble-content :deep(ol) {
  margin: 6px 0;
  padding-left: 20px;
}

.bubble-content :deep(table) {
  border-collapse: collapse;
  margin: 10px 0;
  font-size: 13px;
}

.bubble-content :deep(th),
.bubble-content :deep(td) {
  border: 1px solid #cbd5e1;
  padding: 6px 10px;
  text-align: left;
}

.bubble-content :deep(th) {
  background: #eef2f7;
}

.bubble-content :deep(th:first-child),
.bubble-content :deep(td:first-child) {
  white-space: nowrap;
}

.steps {
  margin-top: 8px;
}

.step {
  margin-bottom: 8px;
}

.step-name {
  font-weight: 700;
  color: #16a34a;
  margin-bottom: 4px;
}

.step pre {
  margin: 0;
  background: #0f172a;
  color: #e2e8f0;
  padding: 10px;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 12px;
}

.composer {
  display: flex;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid #e2e8f0;
}

.composer .el-textarea {
  flex: 1;
}

.hint {
  margin-top: 8px;
  color: var(--color-muted);
  font-size: 11px;
}

/* 对话页沿用运动手记：会话索引为深色，回答区域保持纸张般的阅读感。 */
.toolbar-actions {
  color: var(--color-muted);
}

.chat-layout {
  gap: 20px;
}

.conv-sidebar {
  width: 250px;
  height: calc(100svh - 245px);
  max-height: 900px;
  padding: 16px;
  background: var(--color-primary-deep);
  border: 0;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-2);
}

.conv-list {
  scrollbar-width: thin;
}

.conv-item {
  padding: 12px;
  border-radius: var(--radius-sm);
}

.conv-item:hover {
  background: rgba(247, 244, 233, 0.07);
}

.conv-item.active {
  background: var(--color-accent);
  border-color: var(--color-accent);
}

.conv-title {
  color: var(--color-on-dark);
  font-size: 12px;
}

.conv-meta,
.conv-empty {
  color: var(--color-on-dark-muted);
}

.conv-item.active .conv-title,
.conv-item.active .conv-meta {
  color: var(--color-primary-deep);
}

.conv-item:focus-within .conv-actions,
.conv-item:focus-visible .conv-actions {
  opacity: 1;
}

.conv-actions .el-button {
  color: inherit;
}

.chat-card {
  height: calc(100svh - 245px);
  max-height: 900px;
  padding: 26px;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-1);
}

.messages {
  padding: 8px 10px 20px;
}

.welcome {
  position: relative;
  padding: 40px 16px;
  overflow: hidden;
}

.welcome::after {
  content: "AI";
  position: absolute;
  z-index: 0;
  right: 10px;
  top: -38px;
  color: rgba(23, 60, 48, 0.045);
  font-family: var(--font-display);
  font-size: 180px;
  font-weight: 800;
  line-height: 1;
  pointer-events: none;
}

.welcome > * {
  position: relative;
  z-index: 1;
}

.welcome-title {
  max-width: 440px;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: clamp(25px, 3vw, 36px);
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.04em;
}

.welcome-sub {
  margin-top: 14px;
  color: var(--color-muted);
}

.suggestions {
  max-width: 600px;
  gap: 10px;
}

.suggestions .el-button {
  margin: 0;
  background: transparent;
  border-color: var(--color-border-strong);
  color: var(--color-primary);
  text-align: left;
}

.suggestions .el-button:hover {
  background: var(--color-accent-soft);
  border-color: var(--color-accent);
}

.message-row {
  margin-bottom: 18px;
}

.bubble {
  max-width: min(78%, 760px);
  padding: 14px 17px;
  border-radius: var(--radius-md);
  font-size: 13px;
}

.message-row.user .bubble {
  background: var(--color-primary);
  border-bottom-right-radius: 3px;
  color: var(--color-on-dark);
}

.message-row.assistant .bubble {
  background: var(--color-primary-soft);
  border: 1px solid var(--color-border);
  border-bottom-left-radius: 3px;
}

.think {
  color: var(--color-muted);
}

.bubble-content :deep(th),
.bubble-content :deep(td) {
  border-color: var(--color-border-strong);
}

.bubble-content :deep(th) {
  background: var(--color-surface-strong);
}

.step-name {
  color: var(--color-accent-dark);
}

.step pre {
  background: var(--color-primary-deep);
  color: var(--color-on-dark);
  border-radius: var(--radius-sm);
}

.composer {
  gap: 12px;
  padding-top: 18px;
  border-top-color: var(--color-border);
}

.composer .el-button {
  align-self: flex-end;
  min-height: 46px;
}

.memory-hint,
.memory-empty,
.memory-meta {
  color: var(--color-muted);
}

.memory-item {
  padding: 14px;
  background: var(--color-primary-soft);
  border-color: var(--color-border);
  border-radius: var(--radius-sm);
}

.memory-value {
  color: var(--color-text);
}

@media (hover: none) {
  .conv-actions {
    opacity: 1;
  }
}

@media (max-width: 900px) {
  .chat-layout {
    flex-direction: column;
  }

  .conv-sidebar {
    width: auto;
    height: auto;
    max-height: 220px;
    min-height: 0;
  }

  .chat-card {
    height: calc(100vh - 260px);
  }
}
</style>
