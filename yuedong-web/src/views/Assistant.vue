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
            @click="openConversation(conv.id)"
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
const scrollRef = ref(null)
let controller = null
const suggestions = [
  '我今天的积分和排名是多少？',
  '我这周跑了多少次、总距离多少？',
  '积分规则是什么？',
  '给我一个下周训练建议'
]

function renderMarkdown(text) {
  return DOMPurify.sanitize(marked.parse(text || ''))
}

function pretty(step) {
  return JSON.stringify({ arguments: step.arguments, result: step.result }, null, 2)
}

function memoryTypeLabel(type) {
  return {
    preference: '偏好',
    constraint: '限制',
    goal: '目标',
    profile: '画像'
  }[type] || type || '记忆'
}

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

async function openMemories() {
  memoryDrawer.value = true
  await loadMemories()
}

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

async function scrollBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

function authHeaders(extra = {}) {
  return {
    ...extra,
    Authorization: `Bearer ${auth.token}`
  }
}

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

function abortStream() {
  if (controller) {
    controller.abort()
    controller = null
  }
  loading.value = false
}

function newChat() {
  abortStream()
  activeId.value = null
  messages.value = []
}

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

async function archiveConversation(conv) {
  try {
    const response = await agentFetch(`/agent/conversations/${conv.id}/archive`, { method: 'POST' })
    if (!response.ok) throw new Error('提交归档失败')
    ElMessage.success('已提交归档，后台会异步写入对象存储')
  } catch (e) {
    ElMessage.error(e.message)
  }
}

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

function handleEvent(raw, msg) {
  let eventName = 'message'
  const dataLines = []
  for (const line of raw.split('\n')) {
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

async function ask(text) {
  input.value = text
  await send()
}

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
  const current = controller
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
    if (buffer.trim()) {
      handleEvent(buffer, reply)
    }
    if (!reply.finished && !reply.content) {
      reply.content = '暂时没有得到有效回答。'
    }
  } catch (e) {
    if (e.name === 'AbortError') {
      if (!reply.content) reply.content = '（已停止生成）'
    } else {
      ElMessage.error(e.message)
      if (!reply.content) {
        reply.content = `抱歉，暂时无法完成：${e.message}`
      }
    }
  } finally {
    if (controller === current) {
      controller = null
    }
    loading.value = false
    await scrollBottom()
  }
}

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
  color: #94a3b8;
  font-size: 12px;
  margin-top: 8px;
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
