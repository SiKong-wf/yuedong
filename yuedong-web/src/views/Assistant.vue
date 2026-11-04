<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">AI 运动教练</h2>
        <div style="color: #64748b">可以查积分、排名、运动记录，也可以问训练和规则</div>
      </div>
      <el-tag type="success" effect="plain">只读 Agent</el-tag>
    </div>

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
      <div class="hint">Ctrl + Enter 发送。Agent 只读查询，不会修改你的数据。</div>
    </div>
  </div>
</template>

<script setup>
import { nextTick, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useAuthStore } from '../store'

const auth = useAuthStore()
const input = ref('')
const loading = ref(false)
const messages = ref([])
const scrollRef = ref(null)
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

async function scrollBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

async function ask(text) {
  input.value = text
  await send()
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
  if (eventName === 'delta') {
    msg.content += data.content || ''
  } else if (eventName === 'tool') {
    msg.steps.push({ tool: data.tool, arguments: data.arguments })
  } else if (eventName === 'done') {
    msg.content = data.answer || msg.content
    msg.steps = data.steps || msg.steps
    msg.finished = true
  } else if (eventName === 'error') {
    throw new Error(data.message || 'Agent 调用失败')
  }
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
  try {
    const response = await fetch('/agent/chat/stream', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${auth.token}`
      },
      body: JSON.stringify({ message: text })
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
    ElMessage.error(e.message)
    if (!reply.content) {
      reply.content = `抱歉，暂时无法完成：${e.message}`
    }
  } finally {
    loading.value = false
    await scrollBottom()
  }
}
</script>

<style scoped>
.chat-card {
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
</style>
