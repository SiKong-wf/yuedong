<!--
  页面：AI 运动教练（Assistant）。
  路由：/assistant（需要登录，见 router.js；本页直接 fetch /agent/* 并手动附带 Bearer Token，不走 request.js）。
  核心能力：
  - 开场脉搏（GET /agent/pulse）：展示今日运动积分、连签进度、课表待办与快捷胶囊
  - 流式对话（POST /agent/chat/stream）：逐字 SSE 输出、工具调用轨迹、轻写回执胶囊（notice）、L2 确认卡（POST /agent/actions/:id/confirm）与回复反馈（/feedback）
  - 会话控制：单会话无痕开关（PATCH /agent/conversations/:id）与手动上下文压缩（POST /agent/conversations/:id/compact）
  - 三栏教练档案夹抽屉：健康红线（HEALTH.md + 待确认提案）、本周课表（PLAN.md + 打卡进度）、教练手记（notes/ + retired/ 恢复）
-->
<template>
  <div class="coach-page">
    <div class="toolbar">
      <div>
        <h2 class="page-title">AI 运动教练</h2>
        <div class="pulse-sub">
          <template v-if="pulse && !incognitoMode">
            <span>今日运动积分 <b>{{ pulse.todaySportPoints }}/{{ pulse.dailyCap }}</b></span>
            <span>·</span>
            <span>{{ pulse.signedToday ? `今日已签（连签 ${pulse.continuousSignDays} 天）` : `今日未签（连签 ${pulse.continuousSignDays} 天）` }}</span>
            <template v-if="pulse.myRank">
              <span>·</span>
              <span>{{ pulse.seasonName || '本赛季' }} 第 <b>{{ pulse.myRank }}</b> 名（{{ pulse.mySeasonPoints }} 分）</span>
            </template>
          </template>
          <template v-else>一句话打卡、课表追踪、赛季冲榜与装备省钱顾问</template>
        </div>
      </div>

      <div class="toolbar-actions">
        <el-tooltip content="开启后本会话不读取也不写入你的个人健康档案、课表与手记，适合帮亲友咨询" placement="bottom">
          <el-switch
            v-model="incognitoMode"
            :disabled="loading || loadingMessages || switchingMode || compacting || pendingQueue.length > 0"
            size="small"
            inline-prompt
            active-text="无痕"
            inactive-text="正常"
            @change="onToggleIncognito"
          />
        </el-tooltip>

        <el-tooltip :content="compactTooltip" placement="bottom">
          <el-button
            plain
            size="small"
            :loading="compacting"
            :disabled="!canCompact"
            @click="compactCurrentConversation"
          >
            压缩上下文
          </el-button>
        </el-tooltip>

        <el-badge :value="pulse?.pendingHealthProposals || 0" :hidden="!(pulse?.pendingHealthProposals > 0)">
          <el-button plain size="small" @click="openWorkspace('health')">教练档案夹</el-button>
        </el-badge>
      </div>
    </div>

    <div class="chat-layout">
      <aside class="conv-sidebar">
        <div class="sidebar-top">
          <el-button type="success" style="flex: 1" @click="newChat(false)">+ 新对话</el-button>
          <el-tooltip content="新建无痕对话" placement="top">
            <el-button plain size="default" @click="newChat(true)">无痕</el-button>
          </el-tooltip>
        </div>
        <div v-loading="loadingList" class="conv-list">
          <div
            v-for="conv in conversations"
            :key="conv.id"
            :class="['conv-item', { active: conv.id === activeId }]"
            @click="openConversation(conv.id)"
          >
            <div class="conv-title">
              <span v-if="conv.incognito" class="incognito-badge">无痕</span>
              {{ conv.title }}
            </div>
            <div class="conv-meta">
              {{ formatTime(conv.lastMessageAt) }}
              <span v-if="conv.messageCount">· {{ conv.messageCount }} 条</span>
            </div>
            <div class="conv-actions">
              <el-button link size="small" @click.stop="renameConversation(conv)">改名</el-button>
              <el-button link type="danger" size="small" @click.stop="removeConversation(conv)">删除</el-button>
            </div>
          </div>
          <div v-if="!loadingList && !conversations.length" class="conv-empty">还没有会话</div>
        </div>
      </aside>

      <div class="page-card chat-card">
        <div v-if="incognitoMode" class="incognito-banner">
          当前处于「无痕提问」模式：本会话不加载个人档案，也不会写入长期记忆，适合帮家人或朋友咨询。
        </div>
        <div v-if="activeCompactUntilSeq > 0" class="compact-banner">
          已折叠本会话前 {{ activeCompactUntilSeq }} 条历史消息为精炼摘要（页面仍保留完整历史供翻阅）。
        </div>

        <div ref="scrollRef" v-loading="loadingMessages" class="messages">
          <div v-if="!messages.length" class="welcome">
            <div class="welcome-title">{{ pulse?.greeting || `你好，${auth.user?.nickname || auth.user?.username || '运动伙伴'}` }}</div>
            <div class="welcome-sub">
              {{ !incognitoMode && pulse?.planProgress?.hasPlan ? `本周课表完成度 ${pulse.planProgress.completionRate}%，可以直接点下面胶囊开始：` : '可以直接说“刚慢跑 40 分钟帮我打卡”，或点下面快捷建议：' }}
            </div>
            <div class="suggestions">
              <button
                v-for="(cap, idx) in welcomeCapsules"
                :key="idx"
                type="button"
                class="pulse-capsule"
                @click="ask(cap.prompt)"
              >
                <span class="capsule-tag">{{ cap.tag }}</span>
                <span class="capsule-label">{{ cap.label }}</span>
              </button>
            </div>
          </div>

          <div v-for="(msg, index) in messages" :key="index" :class="['message-row', msg.role]">
            <!-- AI 头像：与登录页品牌标同一套脉搏折线 -->
            <div v-if="msg.role === 'assistant'" class="ai-avatar" aria-hidden="true">
              <svg viewBox="0 0 32 32" fill="none">
                <path d="M7 22.5 13.5 9l4 8L23 7M6 26h20" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </div>

            <div class="msg-body">
              <template v-if="msg.role === 'assistant'">
                <div class="ai-name">悦动</div>
                <button
                  type="button"
                  class="ai-status"
                  :class="{ 'is-open': msg.traceOpen, 'is-live': isStreaming(msg, index) }"
                  :disabled="!msg.steps?.length"
                  @click="toggleTrace(msg)"
                >
                  <span>{{ statusLabel(msg, index) }}</span>
                  <svg v-if="msg.steps?.length" class="ai-status-chev" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path d="M6 3.5 10.5 8 6 12.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
                  </svg>
                </button>
              </template>

              <div class="bubble">
                <div v-if="msg.content" class="bubble-content" v-html="renderMarkdown(msg.content)"></div>

                <!-- L1 轻写回执提示 -->
                <div v-if="msg.notices?.length" class="notice-list">
                  <div v-for="(n, ni) in msg.notices" :key="ni" class="notice-pill">
                    <span>{{ n.text }}</span>
                    <el-button
                      v-if="n.undoable && n.slug && !n.undone"
                      link
                      size="small"
                      type="warning"
                      @click="undoSavedNote(n)"
                    >
                      撤销
                    </el-button>
                    <span v-else-if="n.undone" class="notice-undone">已撤销</span>
                  </div>
                </div>

                <!-- L2 敏感操作交互确认卡（Action Ticket） -->
                <div v-if="msg.actionCards?.length" class="action-cards">
                  <div
                    v-for="card in msg.actionCards"
                    :key="card.ticketId"
                    :class="['action-card', `status-${card.status}`]"
                  >
                    <div class="action-card-head">
                      <span class="action-card-title">{{ card.title }}</span>
                      <span :class="['card-status', `is-${card.status}`]">{{ cardStatusLabel(card.status) }}</span>
                    </div>
                    <div class="action-card-summary">{{ card.summary }}</div>
                    <div v-if="card.details?.length" class="action-card-details">
                      <div v-for="(d, di) in card.details" :key="di" class="detail-row">
                        <span class="detail-label">{{ d.label }}</span>
                        <span class="detail-value">{{ d.value }}</span>
                      </div>
                    </div>
                    <div v-if="card.warning" class="action-card-warn">{{ card.warning }}</div>
                    <div v-if="card.result?.message" class="action-card-result">{{ card.result.message }}</div>
                    <div v-if="card.result?.error" class="action-card-error">{{ card.result.error }}</div>
                    <div v-if="['pending', 'failed'].includes(card.status)" class="action-card-btns">
                      <el-button
                        type="primary"
                        size="small"
                        :loading="confirmingTicketId === card.ticketId"
                        @click="handleActionCard(card, true)"
                      >
                        {{ card.status === 'failed' ? '重试' : '确认执行' }}
                      </el-button>
                      <el-button
                        size="small"
                        :disabled="confirmingTicketId === card.ticketId"
                        @click="handleActionCard(card, false)"
                      >
                        取消
                      </el-button>
                      <span class="action-card-foot">点确认后才会真正执行</span>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 工具调用轨迹：点「已完成 …」展开 -->
              <div v-if="msg.traceOpen && msg.steps?.length" class="trace">
                <div class="trace-head">工具调用 {{ msg.steps.length }} 次</div>
                <div v-for="(step, i) in msg.steps" :key="i" class="step">
                  <div class="step-name">{{ step.tool }}</div>
                  <pre>{{ pretty(step) }}</pre>
                </div>
              </div>

              <div v-if="msg.role === 'assistant' && msg.content && !isStreaming(msg, index)" class="ai-actions">
                <button type="button" class="ai-action" title="复制" @click="copyMessage(msg)">
                  <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <rect x="5.6" y="5.6" width="7.8" height="7.8" rx="1.8" stroke="currentColor" stroke-width="1.4" />
                    <path d="M3.4 10.4V4.6c0-1 .8-1.8 1.8-1.8h5.6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="ai-action"
                  :class="{ 'is-active': msg.feedback === 'up' }"
                  title="有帮助"
                  @click="sendFeedback(msg, 'up')"
                >
                  <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path d="M4.6 7.4h1.9v6.1H4.6z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
                    <path d="M6.5 7.4 9 3.2c.85 0 1.5.65 1.5 1.5v2.2h2.6c.75 0 1.32.68 1.22 1.42l-.62 4.3c-.1.66-.66 1.15-1.32 1.15H6.5" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="ai-action"
                  :class="{ 'is-active': msg.feedback === 'down' }"
                  title="没帮助"
                  @click="sendFeedback(msg, 'down')"
                >
                  <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <g transform="rotate(180 8 8)">
                      <path d="M4.6 7.4h1.9v6.1H4.6z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
                      <path d="M6.5 7.4 9 3.2c.85 0 1.5.65 1.5 1.5v2.2h2.6c.75 0 1.32.68 1.22 1.42l-.62 4.3c-.1.66-.66 1.15-1.32 1.15H6.5" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
                    </g>
                  </svg>
                </button>
                <span class="ai-actions-meta">
                  <template v-if="msg.usage?.total_tokens">共消耗 {{ formatTokens(msg.usage.total_tokens) }} tokens · </template>
                  {{ formatTime(msg.createdAt) }}
                </span>
              </div>
            </div>
          </div>

          <!-- 本地 FIFO 排队中的待发消息：上一轮生成期间允许继续提问 -->
          <div v-for="(item, qi) in pendingQueue" :key="item.id" class="message-row user is-queued">
            <div class="msg-body">
              <div class="queue-meta">
                <span :class="['queue-pill', { 'is-paused': queuePaused }]">
                  {{ queuePaused ? `已暂停排队 · 第 ${qi + 1} 位` : `排队中 · 第 ${qi + 1} 位` }}
                </span>
                <template v-if="editingQueueId !== item.id">
                  <button
                    v-if="queuePaused && !loading && qi === 0"
                    type="button"
                    class="queue-op is-primary"
                    @click="resumePendingQueue"
                  >
                    继续发送
                  </button>
                  <button type="button" class="queue-op" @click="startEditQueued(item)">编辑</button>
                  <button type="button" class="queue-op is-danger" @click="cancelQueued(item.id)">取消</button>
                </template>
              </div>
              <div class="bubble queued-bubble">
                <template v-if="editingQueueId === item.id">
                  <el-input
                    v-model="editingQueueText"
                    type="textarea"
                    :rows="2"
                    resize="none"
                    @keyup.ctrl.enter="saveEditQueued(item.id)"
                  />
                  <div class="queue-edit-actions">
                    <el-button size="small" type="success" @click="saveEditQueued(item.id)">保存</el-button>
                    <el-button size="small" @click="cancelEditQueued">放弃</el-button>
                  </div>
                </template>
                <div v-else class="bubble-content" v-html="renderMarkdown(item.text)"></div>
              </div>
            </div>
          </div>
        </div>

        <div class="composer">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="试试说：刚夜跑了 40 分钟帮我打卡 / 这周怎么冲进前十 / 膝盖不舒服推荐款护膝"
            @keyup.ctrl.enter="send"
          />
          <div class="composer-actions">
            <el-button v-if="loading" type="danger" plain @click="stopCurrentGeneration">停止</el-button>
            <el-button
              type="success"
              :disabled="!input.trim() || switchingMode || loadingMessages || compacting"
              @click="send"
            >
              {{ sendButtonLabel }}
            </el-button>
          </div>
        </div>
        <div class="hint">
          Ctrl + Enter 发送 · 上一轮回复中可继续提问并自动显示「排队中」（支持编辑或取消）；敏感操作均会弹出确认卡。
        </div>
      </div>
    </div>

    <!-- 三栏透明教练档案夹抽屉 -->
    <el-drawer v-model="workspaceDrawer" title="教练档案夹（本地 Markdown 真相）" size="460px">
      <el-tabs v-model="workspaceTab" @tab-change="onWorkspaceTabChange">
        <!-- Tab 1: 健康与条件 HEALTH.md -->
        <el-tab-pane name="health" label="健康与条件">
          <div v-loading="loadingHealth" class="ws-section">
            <div v-if="healthProposals.length" class="proposal-box">
              <div class="ws-subtitle">待你确认的档案变更（{{ healthProposals.length }}）</div>
              <div v-for="p in healthProposals" :key="p.id" class="proposal-card">
                <div class="proposal-text">
                  <b>{{ proposalTitle(p.payload) }}</b><template v-if="proposalSummary(p.payload)">：{{ proposalSummary(p.payload) }}</template>
                  <div v-if="(p.payload?.equipment || []).length" class="proposal-sub">
                    可用器械：+{{ p.payload.equipment.join('、') }}
                  </div>
                  <div v-if="(p.payload?.remove_equipment || p.payload?.removeEquipment || []).length" class="proposal-sub">
                    移除器械：{{ (p.payload.remove_equipment || p.payload.removeEquipment).join('、') }}
                  </div>
                  <div v-if="p.payload?.forbidden_actions?.length || p.payload?.forbiddenActions?.length" class="proposal-sub">
                    禁用动作：{{ (p.payload.forbidden_actions || p.payload.forbiddenActions).join('、') }}
                  </div>
                </div>
                <div class="proposal-actions">
                  <el-button type="success" size="small" @click="decideProposal(p.id, true)">确认写入</el-button>
                  <el-button size="small" @click="decideProposal(p.id, false)">忽略</el-button>
                </div>
              </div>
            </div>

            <div class="ws-hint">
              这里的身体条件、可用器械与伤病红线每轮 100% 注入教练上下文，伤病禁用动作由安全 Hook 在代码层硬拦截。
            </div>
            <el-form label-position="top" size="small">
              <el-form-item label="基础画像（身高/体重/体能基础）">
                <el-input v-model="healthForm.basicInfo" placeholder="例：176cm，74kg，跑步半年基础" />
              </el-form-item>
              <el-form-item label="可用器械（逗号分隔）">
                <el-input v-model="healthForm.equipmentText" placeholder="例：哑铃, 瑜伽垫, 弹力带" />
              </el-form-item>
              <el-form-item label="全局禁用动作（逗号分隔，排课代码硬拦截）">
                <el-input v-model="healthForm.forbiddenText" placeholder="例：跳绳, 大重量深蹲, 下坡冲刺" />
              </el-form-item>
              <el-form-item label="推荐低冲击替代动作（逗号分隔）">
                <el-input v-model="healthForm.alternativesText" placeholder="例：游泳, 椭圆机, 靠墙静蹲" />
              </el-form-item>
            </el-form>

            <div class="ws-head-row">
              <span class="ws-subtitle">伤病记录明细</span>
              <el-button link type="success" size="small" @click="addHealthCondition">+ 新增伤病</el-button>
            </div>
            <div v-for="(cond, idx) in healthForm.conditions" :key="idx" class="cond-row">
              <el-input v-model="cond.part" size="small" placeholder="部位（如左膝）" style="width: 110px" />
              <el-input v-model="cond.description" size="small" placeholder="情况描述" style="flex: 1" />
              <el-button link type="danger" size="small" @click="healthForm.conditions.splice(idx, 1)">删</el-button>
            </div>

            <el-button type="success" :loading="savingHealth" style="width: 100%; margin-top: 12px" @click="saveHealthProfile">
              保存健康档案（HEALTH.md）
            </el-button>
          </div>
        </el-tab-pane>

        <!-- Tab 2: 本周课表 PLAN.md -->
        <el-tab-pane name="plan" label="本周课表">
          <div v-loading="loadingPlan" class="ws-section">
            <template v-if="planData?.items?.length">
              <div class="plan-summary-card">
                <div class="plan-title">{{ planData.title || '本周训练课表' }}</div>
                <div v-if="planData.goal" class="ws-hint" style="margin: 4px 0 8px">{{ planData.goal }}</div>
                <el-progress :percentage="planProgress?.completionRate || 0" status="success" />
                <div class="plan-meta">
                  已完成 {{ planProgress?.completedItems || 0 }}/{{ planProgress?.totalItems || 0 }} 项 ·
                  本周累计运动 {{ planProgress?.totalActualWeekMin || 0 }} 分钟（目标 {{ planProgress?.totalTargetMin || 0 }} 分钟）
                </div>
              </div>

              <div v-for="(item, idx) in (planProgress?.items || [])" :key="idx" class="plan-item-card">
                <div class="plan-item-head">
                  <span>
                    <b>{{ item.day }}</b> · {{ item.sport }}
                    <el-tag v-if="item.isToday" size="small" type="warning" effect="plain" style="margin-left: 6px">今日</el-tag>
                  </span>
                  <el-tag size="small" :type="item.completed ? 'success' : 'info'" effect="plain">
                    {{ item.doneMin }} / {{ item.targetMin }} 分钟
                  </el-tag>
                </div>
                <div v-if="item.note" class="plan-item-note">{{ item.note }}</div>
              </div>
            </template>
            <div v-else class="memory-empty">
              还没有本周课表。可以直接在聊天里告诉教练你的目标，让它为你定制并保存。
            </div>
          </div>
        </el-tab-pane>

        <!-- Tab 3: 教练手记 notes/ & retired/ -->
        <el-tab-pane name="notes" label="教练手记">
          <div v-loading="loadingNotes" class="ws-section">
            <div class="ws-hint">
              目录页每轮常驻前 30 条，模型按需翻阅正文。置顶手记永远受保护不参与自动淡出。
            </div>
            <div v-if="!activeNotes.length" class="memory-empty">还没有记录长期手记</div>
            <div v-for="note in activeNotes" :key="note.slug" class="memory-item">
              <div class="memory-head">
                <div class="memory-tags">
                  <el-tag size="small" effect="plain">{{ noteTypeLabel(note.type) }}</el-tag>
                  <el-tag v-if="note.pinned" size="small" type="warning" effect="plain">已置顶</el-tag>
                </div>
                <div class="memory-ops">
                  <el-button link size="small" @click="toggleNotePin(note)">
                    {{ note.pinned ? '取消置顶' : '置顶' }}
                  </el-button>
                  <el-button link size="small" @click="retireSingleNote(note)">淡出</el-button>
                  <el-button link type="danger" size="small" @click="deleteSingleNote(note)">删除</el-button>
                </div>
              </div>
              <div class="memory-title">{{ note.title }}</div>
              <div class="memory-value">{{ note.body }}</div>
              <div v-if="note.why" class="memory-extra"><b>Why：</b>{{ note.why }}</div>
              <div v-if="note.howToApply" class="memory-extra"><b>适用：</b>{{ note.howToApply }}</div>
              <div class="memory-meta">
                翻阅 {{ note.usedCount }} 次 · 分数 {{ note.score }}
                <span v-if="note.expires"> · 到期 {{ note.expires }}</span>
              </div>
            </div>

            <el-collapse v-if="retiredNotes.length" style="margin-top: 14px">
              <el-collapse-item :title="`已淡出手记（${retiredNotes.length} 条，可一键捞回）`">
                <div v-for="note in retiredNotes" :key="note.slug" class="memory-item retired-item">
                  <div class="memory-head">
                    <el-tag size="small" type="info" effect="plain">{{ noteTypeLabel(note.type) }}</el-tag>
                    <div class="memory-ops">
                      <el-button link type="success" size="small" @click="restoreSingleNote(note)">一键恢复</el-button>
                      <el-button link type="danger" size="small" @click="deleteSingleNote(note)">彻底删除</el-button>
                    </div>
                  </div>
                  <div class="memory-title">{{ note.title }}</div>
                  <div class="memory-value">{{ note.body }}</div>
                </div>
              </el-collapse-item>
            </el-collapse>
          </div>
        </el-tab-pane>
      </el-tabs>
    </el-drawer>
  </div>
</template>

<script setup>
import {
  ElBadge, ElButton, ElCollapse, ElCollapseItem, ElDrawer, ElForm,
  ElFormItem, ElInput, ElMessage, ElMessageBox, ElProgress, ElSwitch,
  ElTabPane, ElTabs, ElTag, ElTooltip
} from 'element-plus'
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useAuthStore } from '../store'

const auth = useAuthStore()
const router = useRouter()

const input = ref('')
const loading = ref(false)
const activeToolName = ref('')
const loadingList = ref(false)
const loadingMessages = ref(false)
const messages = ref([])
const conversations = ref([])
const activeId = ref(null)
const incognitoMode = ref(false)
const confirmingTicketId = ref(null)
const scrollRef = ref(null)
const pulse = ref(null)

// 流式生成期间的实时计时（用于「思考中 12s」状态行）
const liveElapsedMs = ref(0)
let elapsedTimer = null

function startElapsedTimer() {
  stopElapsedTimer()
  const startedAt = Date.now()
  liveElapsedMs.value = 0
  elapsedTimer = setInterval(() => {
    liveElapsedMs.value = Date.now() - startedAt
  }, 500)
}

function stopElapsedTimer() {
  if (elapsedTimer) {
    clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

// 三栏教练档案夹抽屉状态
const workspaceDrawer = ref(false)
const workspaceTab = ref('health')
const loadingHealth = ref(false)
const savingHealth = ref(false)
const healthProposals = ref([])
const healthForm = ref({
  basicInfo: '',
  equipmentText: '',
  forbiddenText: '',
  alternativesText: '',
  conditions: []
})
const loadingPlan = ref(false)
const planData = ref(null)
const planProgress = ref(null)
const loadingNotes = ref(false)
const activeNotes = ref([])
const retiredNotes = ref([])

let controller = null
// 递增版本号，用于丢弃切换会话或中断流后才到达的过期异步结果
let viewVersion = 0
const switchingMode = ref(false)
const compacting = ref(false)

// 本地 FIFO 排队队列：上一轮锁未释放/流式生成中继续提问时进入排队，按序派发
const MAX_PENDING_QUEUE = 5
const pendingQueue = ref([])
const queuePaused = ref(false)
const editingQueueId = ref(null)
const editingQueueText = ref('')

const sendButtonLabel = computed(() => {
  if (!loading.value) return '发送'
  return pendingQueue.value.length > 0 ? `加入排队 (${pendingQueue.value.length})` : '加入排队'
})

const activeConv = computed(() => conversations.value.find((c) => c.id === activeId.value) || null)
const activeCompactUntilSeq = computed(() => Number(activeConv.value?.compactUntilSeq || 0))
const canCompact = computed(
  () =>
    Boolean(activeId.value) &&
    messages.value.length > 4 &&
    !loading.value &&
    pendingQueue.value.length === 0 &&
    !loadingMessages.value &&
    !switchingMode.value &&
    !compacting.value
)
const compactTooltip = computed(() => {
  if (!activeId.value || messages.value.length <= 4) {
    return '对话超过 4 条消息后可手动压缩，将较早历史折叠为摘要以节省上下文并提升缓存命中'
  }
  if (activeCompactUntilSeq.value > 0) {
    return `当前已压缩至第 ${activeCompactUntilSeq.value} 条；点击继续折叠较早消息并保留最近 4 条原文`
  }
  return '将较早历史消息折叠为精炼摘要，保留最近 4 条原文以保护长对话缓存命中率'
})

const fallbackCapsules = [
  { tag: '🏃 一句话打卡', label: '刚慢跑了 30 分钟，帮我打卡并签到', prompt: '我刚慢跑了 30 分钟，帮我完成打卡和今日签到' },
  { tag: '📅 定制课表', label: '帮我制定一份本周训练课表并保存', prompt: '结合我的运动记录和条件，帮我制定一份本周训练课表并保存' },
  { tag: '🏆 冲榜精算', label: '算算我距离赛季前十还差多少分', prompt: '看看我现在的积分、签到和赛季排名，算算进前十还要怎么练' },
  { tag: '🛍️ 装备省钱', label: '推荐运动装备并算算秒杀和最优券', prompt: '结合我的运动习惯看看商城有什么推荐装备，帮我算下最划算的优惠券或秒杀价' }
]

const welcomeCapsules = computed(() => (!incognitoMode.value && pulse.value?.capsules?.length ? pulse.value.capsules : fallbackCapsules))

function renderMarkdown(text) {
  return DOMPurify.sanitize(marked.parse(text || ''))
}

function pretty(step) {
  return JSON.stringify({ arguments: step.arguments, result: step.result }, null, 2)
}

function noteTypeLabel(type) {
  return { profile: '条件画像', feedback: '排课纠正', goal: '阶段目标', episode: '近期体感' }[type] || type
}

function cardStatusLabel(status) {
  return {
    pending: '待确认',
    executing: '执行中',
    succeeded: '已完成',
    cancelled: '已取消',
    expired: '已过期',
    failed: '失败'
  }[status] || status
}

// 毫秒格式化为「5m47s」/「47s」
function formatDuration(ms) {
  const value = Number(ms)
  if (!Number.isFinite(value) || value <= 0) return ''
  const total = Math.round(value / 1000)
  if (total < 60) return `${total}s`
  const minutes = Math.floor(total / 60)
  const seconds = total % 60
  return seconds ? `${minutes}m${seconds}s` : `${minutes}m`
}

function formatTokens(tokens) {
  const value = Number(tokens) || 0
  return value >= 1000 ? `${(value / 1000).toFixed(1)}k` : String(value)
}

function isStreaming(msg, index) {
  return loading.value && msg.role === 'assistant' && index === messages.value.length - 1
}

// 状态行文案：生成中实时计时，完成后展示端到端耗时
function statusLabel(msg, index) {
  if (isStreaming(msg, index)) {
    const tool = activeToolName.value ? ` · ${activeToolName.value}` : ''
    return `思考中 ${formatDuration(liveElapsedMs.value) || '0s'}${tool}`
  }
  if (msg.status === 'timeout') return '已超时'
  if (msg.status === 'error') return '生成失败'
  if (msg.status === 'aborted') return '已中断'
  const duration = formatDuration(msg.elapsedMs)
  return duration ? `已完成 ${duration}` : '已完成'
}

function toggleTrace(msg) {
  if (!msg.steps?.length) return
  msg.traceOpen = !msg.traceOpen
}

async function copyMessage(msg) {
  const text = msg.content || ''
  if (!text) return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const area = document.createElement('textarea')
      area.value = text
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      document.execCommand('copy')
      document.body.removeChild(area)
    }
    ElMessage.success('已复制到剪贴板')
  } catch {
    ElMessage.error('复制失败，请手动选中复制')
  }
}

// 点赞 / 踩：再次点击取消；先乐观更新，请求失败再回滚
async function sendFeedback(msg, rating) {
  if (!activeId.value || !msg.id) {
    ElMessage.warning('这条回复暂不支持反馈')
    return
  }
  const previous = msg.feedback || null
  const next = previous === rating ? null : rating
  msg.feedback = next
  try {
    const res = await agentFetch(`/agent/conversations/${activeId.value}/messages/${msg.id}/feedback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rating: next })
    })
    if (!res.ok) throw new Error('反馈提交失败')
  } catch (e) {
    msg.feedback = previous
    ElMessage.error(e.message)
  }
}

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

async function scrollBottom() {
  await nextTick()
  if (scrollRef.value) {
    scrollRef.value.scrollTop = scrollRef.value.scrollHeight
  }
}

async function agentFetch(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      ...(options.headers || {}),
      Authorization: `Bearer ${auth.token}`
    }
  })
  if (response.status === 401) {
    auth.logout()
    router.push('/login')
    throw new Error('登录已失效，请重新登录')
  }
  return response
}

async function loadPulse() {
  try {
    const res = await agentFetch('/agent/pulse')
    if (res.ok) {
      pulse.value = await res.json()
    }
  } catch {
    // 脉搏失败静默降级到默认胶囊
  }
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

function clearPendingQueue() {
  pendingQueue.value = []
  queuePaused.value = false
  editingQueueId.value = null
  editingQueueText.value = ''
}

function abortStream({ clearQueue = true } = {}) {
  viewVersion++
  if (controller) {
    controller.abort()
    controller = null
  }
  stopElapsedTimer()
  loading.value = false
  activeToolName.value = ''
  if (clearQueue) {
    clearPendingQueue()
  }
}

function stopCurrentGeneration() {
  if (!loading.value) return
  const lastMsg = messages.value[messages.value.length - 1]
  abortStream({ clearQueue: false })
  if (lastMsg && lastMsg.role === 'assistant' && !lastMsg.status) {
    lastMsg.status = 'aborted'
    if (!lastMsg.content) lastMsg.content = '（本次回答已中断）'
  }
  if (pendingQueue.value.length > 0) {
    queuePaused.value = true
    ElMessage.info('已停止当前回复，排队中的消息已暂停，可点击「继续发送」或取消')
  }
}

function startEditQueued(item) {
  editingQueueId.value = item.id
  editingQueueText.value = item.text
}

function cancelEditQueued() {
  editingQueueId.value = null
  editingQueueText.value = ''
}

function saveEditQueued(id) {
  const cleaned = editingQueueText.value.trim()
  if (!cleaned) {
    ElMessage.warning('排队消息内容不能为空')
    return
  }
  const target = pendingQueue.value.find((q) => q.id === id)
  if (target) target.text = cleaned
  cancelEditQueued()
}

function cancelQueued(id) {
  pendingQueue.value = pendingQueue.value.filter((q) => q.id !== id)
  if (editingQueueId.value === id) cancelEditQueued()
  if (!pendingQueue.value.length) queuePaused.value = false
}

function resumePendingQueue() {
  if (loading.value || !pendingQueue.value.length) return
  queuePaused.value = false
  drainNextQueued()
}

function drainNextQueued() {
  if (loading.value || queuePaused.value || !pendingQueue.value.length) return
  const nextItem = pendingQueue.value.shift()
  if (!nextItem) return
  if (editingQueueId.value === nextItem.id) cancelEditQueued()
  dispatchMessage(nextItem.text, nextItem.clientMessageId)
}

function newChat(incognito = false) {
  abortStream()
  loadingMessages.value = false
  activeId.value = null
  messages.value = []
  incognitoMode.value = !!incognito
}

async function onToggleIncognito(val) {
  if (!activeId.value) return
  const version = viewVersion
  switchingMode.value = true
  try {
    const res = await agentFetch(`/agent/conversations/${activeId.value}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ incognito: !!val })
    })
    if (!res.ok) throw new Error('切换无痕状态失败')
    await loadConversations()
  } catch (e) {
    if (version === viewVersion) incognitoMode.value = !val
    ElMessage.error(e.message)
  } finally {
    switchingMode.value = false
  }
}

async function compactCurrentConversation() {
  if (!canCompact.value) return
  const convId = activeId.value
  const version = viewVersion
  compacting.value = true
  try {
    const res = await agentFetch(`/agent/conversations/${convId}/compact?keep_recent=4`, {
      method: 'POST'
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(body.detail || '压缩上下文失败')
    if (version !== viewVersion || activeId.value !== convId) return
    if (body.compacted) {
      ElMessage.success(`已完成压缩：折叠较早 ${body.foldedCount} 条消息，保留最近 ${body.keptCount} 条原文`)
      await loadConversations()
    } else {
      ElMessage.info(body.reason || '当前未折叠消息较少，暂无需压缩')
    }
  } catch (e) {
    if (version === viewVersion) ElMessage.error(e.message)
  } finally {
    compacting.value = false
  }
}

async function openConversation(id) {
  if (id === activeId.value) return
  abortStream()
  const version = viewVersion
  activeId.value = id
  messages.value = []
  loadingMessages.value = true
  try {
    const response = await agentFetch(`/agent/conversations/${id}/messages?limit=100`)
    if (!response.ok) throw new Error('加载历史消息失败')
    const body = await response.json()
    if (version !== viewVersion) return
    incognitoMode.value = !!body.conversation?.incognito
    const rows = body.messages || []
    messages.value = rows.map((item, idx) => {
      // 老消息没有 elapsedMs 时，用「上一条用户消息 → 本条回复」的落盘时间差兜底
      let elapsedMs = item.elapsedMs
      if (elapsedMs == null && item.role === 'assistant') {
        const prev = rows[idx - 1]
        const gap = new Date(item.createdAt).getTime() - new Date(prev?.createdAt).getTime()
        if (Number.isFinite(gap) && gap > 0) elapsedMs = gap
      }
      return {
        id: item.id,
        role: item.role,
        content: item.content,
        status: item.status,
        steps: item.steps || [],
        notices: item.notices || [],
        actionCards: item.actionCards || [],
        elapsedMs,
        usage: item.usage || null,
        feedback: item.feedback || null,
        createdAt: item.createdAt,
        traceOpen: false
      }
    })
    await scrollBottom()
  } catch (e) {
    if (version === viewVersion) ElMessage.error(e.message)
  } finally {
    if (version === viewVersion) loadingMessages.value = false
  }
}

async function renameConversation(conv) {
  try {
    const { value } = await ElMessageBox.prompt('输入新的会话名称', '重命名', {
      inputValue: conv.title,
      inputValidator: (text) => !!text?.trim() || '名称不能为空'
    })
    const res = await agentFetch(`/agent/conversations/${conv.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: value.trim() })
    })
    if (!res.ok) throw new Error('重命名失败')
    await loadConversations()
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

async function removeConversation(conv) {
  try {
    await ElMessageBox.confirm(`删除会话「${conv.title}」？（不会删除你的健康档案和长期手记）`, '删除会话', {
      type: 'warning'
    })
    const res = await agentFetch(`/agent/conversations/${conv.id}`, { method: 'DELETE' })
    if (!res.ok) throw new Error('删除失败')
    if (activeId.value === conv.id) newChat(false)
    await loadConversations()
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

function ask(promptText) {
  input.value = promptText
  send()
}

async function send() {
  const text = input.value.trim()
  if (!text || switchingMode.value || loadingMessages.value || compacting.value) return

  // 上一轮尚未结束（锁未释放）时，进入前端 FIFO 排队队列并展示「排队中」
  if (loading.value) {
    if (pendingQueue.value.length >= MAX_PENDING_QUEUE) {
      ElMessage.warning(`最多同时排队 ${MAX_PENDING_QUEUE} 条消息，请稍候再发送`)
      return
    }
    const cmid = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`
    pendingQueue.value.push({
      id: cmid,
      text,
      clientMessageId: cmid,
      createdAt: new Date().toISOString()
    })
    queuePaused.value = false
    input.value = ''
    await scrollBottom()
    return
  }

  input.value = ''
  await dispatchMessage(text)
}

async function dispatchMessage(text, presetClientMessageId = null) {
  const version = viewVersion
  loading.value = true
  activeToolName.value = ''
  let hitConversationBusy = false

  messages.value.push({ role: 'user', content: text, createdAt: new Date().toISOString() })
  const assistantMsg = {
    role: 'assistant',
    content: '',
    steps: [],
    notices: [],
    actionCards: [],
    elapsedMs: null,
    usage: null,
    feedback: null,
    createdAt: new Date().toISOString(),
    traceOpen: false
  }
  messages.value.push(assistantMsg)
  const reactiveAssistant = messages.value[messages.value.length - 1]
  startElapsedTimer()
  await scrollBottom()

  if (version !== viewVersion) return
  controller = new AbortController()
  const clientMessageId = presetClientMessageId || (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()))
  try {
    const response = await agentFetch('/agent/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify({
        message: text,
        conversation_id: activeId.value,
        incognito: incognitoMode.value,
        client_message_id: clientMessageId
      })
    })
    if (!response.ok || !response.body) {
      let detail = `请求失败（HTTP ${response.status}）`
      try {
        const errBody = await response.json()
        detail = errBody.detail || detail
      } catch {
        // 非 JSON 错误响应时保留默认 HTTP 状态提示
      }
      const httpErr = new Error(detail)
      if (response.status === 409) httpErr.code = 'CONVERSATION_BUSY'
      throw httpErr
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    while (true) {
      const { value, done } = await reader.read()
      if (version !== viewVersion) return
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      // 保留末尾未以空行结束的不完整帧，等下一个 chunk 拼全后再解析
      buffer = blocks.pop() || ''

      for (const block of blocks) {
        if (version !== viewVersion) return
        let eventName = 'message'
        const dataLines = []
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) eventName = line.slice(6).trim()
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
        }
        if (!dataLines.length) continue
        let data
        try {
          data = JSON.parse(dataLines.join('\n'))
        } catch {
          continue
        }

        if (eventName === 'start') {
          if (data.conversation_id) activeId.value = data.conversation_id
        } else if (eventName === 'delta') {
          activeToolName.value = ''
          reactiveAssistant.content += data.content || ''
          await scrollBottom()
        } else if (eventName === 'tool') {
          activeToolName.value = data.tool || ''
          await scrollBottom()
        } else if (eventName === 'notice') {
          reactiveAssistant.notices.push({ ...data, undone: false })
          await scrollBottom()
        } else if (eventName === 'action_card') {
          reactiveAssistant.actionCards.push(data)
          await scrollBottom()
        } else if (eventName === 'done') {
          if (!reactiveAssistant.content && data.answer) {
            reactiveAssistant.content = data.answer
          }
          reactiveAssistant.steps = data.steps || []
          reactiveAssistant.elapsedMs = data.elapsed_ms ?? Date.now() - new Date(reactiveAssistant.createdAt).getTime()
          reactiveAssistant.usage = data.usage || null
          reactiveAssistant.id = data.assistant_message_id || reactiveAssistant.id
          reactiveAssistant.createdAt = new Date().toISOString()
          if (data.conversation_id) activeId.value = data.conversation_id
          await scrollBottom()
        } else if (eventName === 'error') {
          const streamErr = new Error(data.message || '教练回答出错')
          if (data.code) streamErr.code = data.code
          throw streamErr
        }
      }
    }
    await Promise.all([loadConversations(), loadPulse()])
  } catch (e) {
    if (version !== viewVersion) return
    if (e.name === 'AbortError') {
      reactiveAssistant.status = 'aborted'
    } else if (e.code === 'TURN_TIMEOUT') {
      const tip = e.message || '本轮回复已超时，请稍后重试。'
      reactiveAssistant.content = reactiveAssistant.content
        ? `${reactiveAssistant.content}\n\n（${tip}）`
        : tip
      reactiveAssistant.status = 'timeout'
      ElMessage.warning(tip)
    } else if (e.code === 'CONVERSATION_BUSY') {
      hitConversationBusy = true
      const busyTip = '当前会话正在其他窗口生成回复，请稍后再试'
      reactiveAssistant.content = reactiveAssistant.content || busyTip
      reactiveAssistant.status = 'error'
      if (pendingQueue.value.length > 0) queuePaused.value = true
      ElMessage.warning(busyTip)
    } else {
      reactiveAssistant.content = reactiveAssistant.content || `调用失败：${e.message}`
      reactiveAssistant.status = 'error'
      ElMessage.error(e.message)
    }
  } finally {
    if (version === viewVersion) {
      stopElapsedTimer()
      loading.value = false
      activeToolName.value = ''
      controller = null
      if (!hitConversationBusy && !queuePaused.value && pendingQueue.value.length > 0) {
        await nextTick()
        if (version === viewVersion && !loading.value && !queuePaused.value) {
          drainNextQueued()
        }
      }
    }
  }
}

async function handleActionCard(card, confirm) {
  confirmingTicketId.value = card.ticketId
  try {
    const res = await agentFetch(`/agent/actions/${card.ticketId}/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirm })
    })
    const body = await res.json()
    if (!res.ok) {
      card.status = res.status === 404 || body.detail?.includes('过期') ? 'expired' : 'failed'
      card.result = { error: body.detail || '执行失败' }
      throw new Error(card.result.error)
    }
    Object.assign(card, body.card)
    ElMessage.success(confirm ? (body.card?.result?.message || '已确认执行') : '已取消操作')
    await loadPulse()
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    confirmingTicketId.value = null
  }
}

async function undoSavedNote(notice) {
  if (!notice.slug) return
  try {
    const res = await agentFetch(`/agent/workspace/notes/${notice.slug}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'retire' })
    })
    if (!res.ok) throw new Error('撤销失败')
    notice.undone = true
    ElMessage.success('已撤销并移入淡出区')
  } catch (e) {
    ElMessage.error(e.message)
  }
}

// ---------------------------------------------------------------------------
// 教练档案夹抽屉加载与编辑
// ---------------------------------------------------------------------------

function splitList(text) {
  return (text || '')
    .split(/[,，、\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
}

async function openWorkspace(tab = 'health') {
  workspaceTab.value = tab
  workspaceDrawer.value = true
  await onWorkspaceTabChange(tab)
}

async function onWorkspaceTabChange(tab) {
  if (tab === 'health') await loadHealth()
  else if (tab === 'plan') await loadPlan()
  else if (tab === 'notes') await loadNotes()
}

async function loadHealth() {
  loadingHealth.value = true
  try {
    const res = await agentFetch('/agent/workspace/health')
    if (!res.ok) throw new Error('加载健康档案失败')
    const body = await res.json()
    const h = body.health || {}
    healthProposals.value = body.proposals || []
    healthForm.value = {
      basicInfo: h.basicInfo || '',
      equipmentText: (h.equipment || []).join(', '),
      forbiddenText: (h.forbiddenActions || []).join(', '),
      alternativesText: (h.safeAlternatives || []).join(', '),
      conditions: (h.conditions || []).map((c) => ({ ...c }))
    }
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingHealth.value = false
  }
}

function proposalTitle(payload) {
  if (!payload) return '档案变更'
  if (payload.part) return payload.part
  const hasEquipOrBasic =
    Boolean(payload.basic_info || payload.basicInfo) ||
    Boolean((payload.equipment || []).length) ||
    Boolean((payload.remove_equipment || payload.removeEquipment || []).length)
  return hasEquipOrBasic ? '运动条件与器械' : '健康档案'
}

function proposalSummary(payload) {
  if (!payload) return ''
  return payload.description || payload.basic_info || payload.basicInfo || ''
}

function addHealthCondition() {
  healthForm.value.conditions.push({ part: '', description: '', forbiddenActions: [], safeAlternatives: [] })
}

async function saveHealthProfile() {
  savingHealth.value = true
  try {
    const res = await agentFetch('/agent/workspace/health', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        basicInfo: healthForm.value.basicInfo,
        equipment: splitList(healthForm.value.equipmentText),
        forbiddenActions: splitList(healthForm.value.forbiddenText),
        safeAlternatives: splitList(healthForm.value.alternativesText),
        conditions: healthForm.value.conditions
      })
    })
    if (!res.ok) throw new Error('保存健康档案失败')
    ElMessage.success('健康档案（HEALTH.md）已保存')
    await Promise.all([loadHealth(), loadPulse()])
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    savingHealth.value = false
  }
}

async function decideProposal(proposalId, accept) {
  try {
    const res = await agentFetch(`/agent/workspace/health/proposals/${proposalId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ accept })
    })
    if (!res.ok) throw new Error('处理提案失败')
    ElMessage.success(accept ? '已写入健康档案' : '已忽略该提案')
    await Promise.all([loadHealth(), loadPulse()])
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function loadPlan() {
  loadingPlan.value = true
  try {
    const res = await agentFetch('/agent/workspace/plan')
    if (!res.ok) throw new Error('加载课表失败')
    const body = await res.json()
    planData.value = body.plan || null
    planProgress.value = body.progress || null
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingPlan.value = false
  }
}

async function loadNotes() {
  loadingNotes.value = true
  try {
    const res = await agentFetch('/agent/workspace/notes?include_retired=true')
    if (!res.ok) throw new Error('加载手记失败')
    const body = await res.json()
    activeNotes.value = body.active || []
    retiredNotes.value = body.retired || []
  } catch (e) {
    ElMessage.error(e.message)
  } finally {
    loadingNotes.value = false
  }
}

async function toggleNotePin(note) {
  try {
    const res = await agentFetch(`/agent/workspace/notes/${note.slug}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pinned: !note.pinned })
    })
    if (!res.ok) throw new Error('更新置顶失败')
    await loadNotes()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function retireSingleNote(note) {
  try {
    const res = await agentFetch(`/agent/workspace/notes/${note.slug}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'retire' })
    })
    if (!res.ok) throw new Error('淡出失败')
    await loadNotes()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function restoreSingleNote(note) {
  try {
    const res = await agentFetch(`/agent/workspace/notes/${note.slug}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'restore' })
    })
    if (!res.ok) throw new Error('恢复失败')
    ElMessage.success(`已恢复「${note.title}」到活跃目录`)
    await loadNotes()
  } catch (e) {
    ElMessage.error(e.message)
  }
}

async function deleteSingleNote(note) {
  try {
    await ElMessageBox.confirm(`彻底删除手记「${note.title}」？`, '删除手记', { type: 'warning' })
    const res = await agentFetch(`/agent/workspace/notes/${note.slug}`, { method: 'DELETE' })
    if (!res.ok) throw new Error('删除失败')
    await loadNotes()
  } catch (e) {
    if (e !== 'cancel' && e?.message) ElMessage.error(e.message)
  }
}

onUnmounted(abortStream)

onMounted(() => {
  loadPulse()
  loadConversations()
})
</script>

<style scoped>
.pulse-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--color-muted);
  font-size: 13px;
  margin-top: 4px;
}

.toolbar-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.chat-layout {
  display: flex;
  gap: 20px;
}

.conv-sidebar {
  width: 256px;
  height: calc(100svh - 245px);
  max-height: 900px;
  padding: 16px;
  background: var(--color-primary-deep);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-2);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sidebar-top {
  display: flex;
  gap: 8px;
}

.conv-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.conv-item {
  padding: 11px 12px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.15s;
}

.conv-item:hover {
  background: rgba(247, 244, 233, 0.08);
}

.conv-item.active {
  background: var(--color-accent);
}

.conv-title {
  color: var(--color-on-dark);
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.incognito-badge {
  display: inline-block;
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.18);
  margin-right: 4px;
}

.conv-meta,
.conv-empty {
  font-size: 11px;
  color: var(--color-on-dark-muted);
  margin-top: 3px;
}

.conv-item.active .conv-title,
.conv-item.active .conv-meta {
  color: var(--color-primary-deep);
}

.conv-actions {
  margin-top: 4px;
  display: flex;
  gap: 8px;
  opacity: 0;
  transition: opacity 0.15s;
}

.conv-item:hover .conv-actions,
.conv-item.active .conv-actions {
  opacity: 1;
}

.conv-actions .el-button {
  color: inherit;
  padding: 0;
}

.chat-card {
  flex: 1;
  height: calc(100svh - 245px);
  max-height: 900px;
  padding: 22px 26px;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-1);
  display: flex;
  flex-direction: column;
}

.incognito-banner {
  background: #fef3c7;
  color: #92400e;
  border-radius: var(--radius-sm);
  padding: 7px 12px;
  font-size: 12px;
  margin-bottom: 10px;
}

.compact-banner {
  background: #ecfdf5;
  color: #065f46;
  border-radius: var(--radius-sm);
  padding: 6px 12px;
  font-size: 12px;
  margin-bottom: 10px;
}

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 6px 8px 18px;
}

.welcome {
  padding: 30px 12px;
}

.welcome-title {
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: clamp(24px, 3vw, 34px);
  font-weight: 600;
  line-height: 1.35;
}

.welcome-sub {
  margin-top: 10px;
  color: var(--color-muted);
  font-size: 13px;
}

.suggestions {
  margin-top: 18px;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 10px;
}

.pulse-capsule {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--color-border-strong);
  background: var(--color-primary-soft);
  cursor: pointer;
  text-align: left;
  transition: all 0.15s;
}

.pulse-capsule:hover {
  border-color: var(--color-accent);
  background: var(--color-accent-soft);
}

.capsule-tag {
  font-size: 11px;
  font-weight: 700;
  color: var(--color-primary);
}

.capsule-label {
  font-size: 13px;
  color: var(--color-text);
  line-height: 1.45;
}

.message-row {
  display: flex;
  gap: 12px;
  margin-bottom: 26px;
}

.message-row.user {
  justify-content: flex-end;
}

/* AI 头像：与登录页品牌标同一套脉搏折线，深绿底 + 橙色线 */
.ai-avatar {
  flex-shrink: 0;
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  margin-top: 2px;
  background: var(--color-primary);
  border-radius: 50%;
  color: var(--color-accent);
}

.ai-avatar svg {
  width: 18px;
  height: 18px;
}

.msg-body {
  flex: 1;
  min-width: 0;
  max-width: min(86%, 780px);
}

.message-row.user .msg-body {
  flex: 0 1 auto;
  max-width: min(78%, 640px);
}

.ai-name {
  color: var(--color-primary-deep);
  font-size: 13.5px;
  font-weight: 700;
  letter-spacing: 0.02em;
  line-height: 1.4;
}

/* 「已完成 5m47s ›」状态行：可点开工具轨迹 */
.ai-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin: 2px 0 8px;
  padding: 2px 0;
  background: none;
  border: 0;
  color: var(--color-muted);
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
  transition: color var(--dur-fast) ease-out;
}

.ai-status:disabled {
  cursor: default;
}

.ai-status:not(:disabled):hover {
  color: var(--color-primary);
}

.ai-status.is-live {
  color: var(--color-accent-dark);
  cursor: default;
}

.ai-status-chev {
  width: 12px;
  height: 12px;
  transition: transform var(--dur-fast) ease-out;
}

.ai-status.is-open .ai-status-chev {
  transform: rotate(90deg);
}

.bubble {
  color: var(--color-text);
  font-size: 14px;
  line-height: 1.75;
}

/* AI 回复直接落在纸面上，仅用户消息使用深绿气泡 */
.message-row.user .bubble {
  padding: 11px 16px;
  background: var(--color-primary);
  color: var(--color-on-dark);
  border-radius: var(--radius-md);
  border-bottom-right-radius: 3px;
}

.bubble-content :deep(p) {
  margin: 8px 0;
}

.bubble-content :deep(p:first-child) {
  margin-top: 0;
}

.bubble-content :deep(p:last-child) {
  margin-bottom: 0;
}

.bubble-content :deep(code) {
  padding: 1px 5px;
  background: rgba(23, 60, 48, 0.07);
  border-radius: 4px;
  font-family: var(--font-display);
  font-size: 12.5px;
}

.bubble-content :deep(table) {
  border-collapse: collapse;
  margin: 10px 0;
  font-size: 12.5px;
}

.bubble-content :deep(th),
.bubble-content :deep(td) {
  border: 1px solid var(--color-border-strong);
  padding: 5px 9px;
}

.notice-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.notice-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: fit-content;
  padding: 4px 10px;
  background: var(--color-primary-soft);
  border: 1px solid var(--color-border);
  border-radius: 999px;
  color: var(--color-primary);
  font-size: 12px;
}

.notice-undone {
  color: var(--color-muted);
  font-size: 11px;
}

/* L2 确认卡：使用「左侧色条 + 状态胶囊」表达状态 */
.action-cards {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.action-card {
  position: relative;
  overflow: hidden;
  padding: 14px 16px 14px 20px;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-1);
}

.action-card::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--color-accent);
}

.action-card.status-succeeded::before {
  background: var(--color-primary);
}

.action-card.status-cancelled,
.action-card.status-expired {
  box-shadow: none;
}

.action-card.status-cancelled::before,
.action-card.status-expired::before {
  background: var(--color-border-strong);
}

.action-card.status-failed::before {
  background: var(--color-danger);
}

.action-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 6px;
}

.action-card-title {
  color: var(--color-primary-deep);
  font-size: 14px;
  font-weight: 700;
}

.card-status {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 9px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.card-status::before {
  content: "";
  width: 5px;
  height: 5px;
  background: currentColor;
  border-radius: 50%;
}

.card-status.is-pending,
.card-status.is-executing {
  background: var(--color-accent-soft);
  color: var(--color-accent-dark);
}

.card-status.is-succeeded {
  background: var(--color-primary-soft);
  color: var(--color-primary);
}

.card-status.is-cancelled,
.card-status.is-expired {
  background: #ecebe4;
  color: var(--color-muted);
}

.card-status.is-failed {
  background: #f7e8e4;
  color: var(--color-danger);
}

.action-card-summary {
  color: var(--color-text);
  font-size: 13.5px;
}

.action-card-details {
  margin: 10px 0;
  padding: 6px 12px;
  background: var(--color-bg);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
}

.detail-row {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  padding: 5px 0;
}

.detail-row + .detail-row {
  border-top: 1px dashed var(--color-border);
}

.detail-label {
  color: var(--color-muted);
}

.detail-value {
  color: var(--color-primary-deep);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.action-card-warn {
  margin-bottom: 10px;
  padding: 7px 10px;
  background: var(--color-accent-soft);
  border-radius: var(--radius-sm);
  color: var(--color-accent-dark);
  font-size: 12px;
}

.action-card-result {
  color: var(--color-primary);
  font-size: 12.5px;
  font-weight: 700;
}

.action-card-error {
  color: var(--color-danger);
  font-size: 12.5px;
}

.action-card-btns {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}

.action-card-btns .el-button {
  min-height: 34px;
  padding: 6px 18px;
}

.action-card-foot {
  margin-left: 4px;
  color: var(--color-muted);
  font-size: 11.5px;
}

/* 工具调用轨迹面板 */
.trace {
  margin-top: 10px;
  padding: 10px 12px;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}

.trace-head {
  margin-bottom: 8px;
  color: var(--color-muted);
  font-size: 12px;
  font-weight: 700;
}

.step + .step {
  margin-top: 10px;
}

.step-name {
  margin-bottom: 4px;
  color: var(--color-accent-dark);
  font-size: 12px;
  font-weight: 700;
}

.step pre {
  margin: 0;
  padding: 8px;
  overflow-x: auto;
  background: var(--color-primary-deep);
  border-radius: var(--radius-sm);
  color: var(--color-on-dark);
  font-size: 11.5px;
}

/* 回复操作栏：复制 / 点赞 / 踩 */
.ai-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-top: 6px;
}

.ai-action {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  padding: 0;
  background: none;
  border: 0;
  border-radius: var(--radius-sm);
  color: var(--color-muted);
  cursor: pointer;
  transition: background var(--dur-fast) ease-out, color var(--dur-fast) ease-out;
}

.ai-action svg {
  width: 16px;
  height: 16px;
}

.ai-action:hover {
  background: rgba(23, 60, 48, 0.07);
  color: var(--color-primary);
}

.ai-action.is-active {
  background: var(--color-accent-soft);
  color: var(--color-accent-dark);
}

.ai-actions-meta {
  margin-left: 8px;
  color: var(--color-muted);
  font-size: 11.5px;
  font-variant-numeric: tabular-nums;
}

.composer {
  display: flex;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--color-border);
}

.composer .el-textarea {
  flex: 1;
}

.composer-actions {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

.composer-actions .el-button {
  min-height: 46px;
}

.message-row.user.is-queued {
  margin-bottom: 18px;
}

.queue-meta {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
}

.queue-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--color-accent-soft);
  color: var(--color-accent-dark);
  font-size: 11.5px;
  font-weight: 600;
}

.queue-pill.is-paused {
  background: #f1f5f9;
  color: #475569;
}

.queue-op {
  padding: 0;
  border: 0;
  background: none;
  color: var(--color-muted);
  font-size: 12px;
  cursor: pointer;
}

.queue-op:hover {
  color: var(--color-primary);
}

.queue-op.is-primary {
  color: var(--color-primary);
  font-weight: 600;
}

.queue-op.is-danger:hover {
  color: #dc2626;
}

.message-row.user .bubble.queued-bubble {
  background: var(--color-primary-soft);
  color: var(--color-primary-deep);
  border: 1px dashed var(--color-border-strong);
}

.queue-edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 8px;
}

.hint {
  margin-top: 6px;
  color: var(--color-muted);
  font-size: 11px;
}

.ws-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ws-hint {
  font-size: 12px;
  color: var(--color-muted);
  line-height: 1.5;
}

.ws-subtitle {
  font-size: 13px;
  font-weight: 700;
  color: var(--color-primary-deep);
}

.ws-head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.proposal-box {
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: var(--radius-sm);
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.proposal-card {
  background: #ffffff;
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 12.5px;
}

.proposal-sub {
  color: #b45309;
  font-size: 12px;
  margin-top: 4px;
}

.proposal-actions {
  margin-top: 8px;
  display: flex;
  gap: 8px;
}

.cond-row {
  display: flex;
  gap: 6px;
  align-items: center;
}

.plan-summary-card,
.plan-item-card,
.memory-item {
  background: var(--color-primary-soft);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  padding: 12px;
}

.plan-title {
  font-weight: 700;
  font-size: 14px;
  color: var(--color-primary-deep);
}

.plan-meta {
  font-size: 12px;
  color: var(--color-muted);
  margin-top: 6px;
}

.plan-item-head,
.memory-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.plan-item-note {
  font-size: 12px;
  color: var(--color-muted);
  margin-top: 4px;
}

.memory-tags,
.memory-ops {
  display: flex;
  align-items: center;
  gap: 6px;
}

.memory-title {
  font-weight: 700;
  font-size: 13.5px;
  color: var(--color-primary-deep);
  margin-top: 6px;
}

.memory-value {
  font-size: 12.5px;
  color: var(--color-text);
  margin-top: 4px;
  line-height: 1.5;
}

.memory-extra {
  font-size: 12px;
  color: #334155;
  margin-top: 4px;
}

.memory-meta {
  font-size: 11px;
  color: var(--color-muted);
  margin-top: 6px;
}

.retired-item {
  opacity: 0.85;
  margin-bottom: 8px;
}

.memory-empty {
  text-align: center;
  color: var(--color-muted);
  padding: 28px 12px;
  font-size: 13px;
}

@media (max-width: 900px) {
  .chat-layout {
    flex-direction: column;
  }
  .conv-sidebar {
    width: auto;
    height: auto;
    max-height: 220px;
  }
  .chat-card {
    height: calc(100vh - 260px);
  }
}
</style>
