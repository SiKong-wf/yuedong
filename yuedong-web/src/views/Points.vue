<!--
  页面：积分与签到（Points）。
  路由：/points（需要登录，见 router.js）。
  依赖接口：getTodayPoints（今日积分）、getSignRecords（按月签到情况）、
  getPointsRecords（积分流水分页，可按类型过滤）、sign（每日签到）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">积分与签到</h2>
        <div style="color: #64748b">每日运动积分上限 100 分，签到额外获得积分</div>
      </div>
      <el-button class="sign-button" type="warning" :loading="signing" :disabled="signedToday" @click="doSign">
        {{ signedToday ? '今日已签到' : '每日签到' }}
      </el-button>
    </div>

    <div class="stat-grid">
      <div class="stat-card">
        <div class="stat-label">今日积分</div>
        <div class="stat-value">{{ today.totalPoints || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">连续签到</div>
        <div class="stat-value orange">{{ signInfo.continuousDays || 0 }} 天</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">本月签到</div>
        <div class="stat-value blue">{{ signInfo.signedDays?.length || 0 }} 天</div>
      </div>
    </div>

    <section class="page-card sign-panel">
      <div class="sign-layout">
        <div class="sign-calendar">
          <div class="sign-head">
            <div>
              <span class="section-kicker">CHECK-IN CALENDAR</span>
              <h3>本月签到</h3>
            </div>
            <span class="sign-month">{{ signInfo.month }} · 已签 {{ signedCount }} 天</span>
          </div>
          <div class="sign-week">
            <span v-for="w in weekLabels" :key="w">{{ w }}</span>
          </div>
          <div class="sign-grid">
            <div
              v-for="cell in calendarCells"
              :key="cell.key"
              class="sign-cell"
              :class="{
                'is-blank': cell.blank,
                'is-signed': cell.signed,
                'is-missed': !cell.signed && !cell.future && !cell.blank,
                'is-today': cell.today
              }"
            >
              <span v-if="!cell.blank">{{ cell.day }}</span>
            </div>
          </div>
          <div class="sign-legend">
            <span><i class="legend-dot signed"></i>已签到</span>
            <span><i class="legend-dot missed"></i>未签到</span>
            <span><i class="legend-dot today"></i>今天</span>
          </div>
        </div>

        <aside class="sign-insight">
          <span class="section-kicker">MONTHLY RHYTHM</span>
          <div class="sign-ring" :style="{ '--sign-progress': signRate + '%' }">
            <strong>{{ signRate }}<small>%</small></strong>
            <span>本月完成率</span>
          </div>
          <div class="sign-progress-copy">
            <strong>{{ signedCount }} / {{ elapsedDays }} 天</strong>
            <span>截至今天，本月已签到</span>
          </div>
          <div class="sign-streak">
            <span>连续签到</span>
            <strong>{{ signInfo.continuousDays || 0 }}<small>天</small></strong>
          </div>
          <p>稳定比偶尔爆发更重要。每天来签个到，再去完成一次运动。</p>
        </aside>
      </div>
    </section>

    <div class="page-card">
      <div class="toolbar">
        <h3 style="margin: 0">积分流水</h3>
        <el-select v-model="type" clearable placeholder="全部类型" style="width: 150px" @change="loadRecords">
          <el-option label="运动积分" :value="1" />
          <el-option label="签到" :value="2" />
          <el-option label="调整" :value="4" />
        </el-select>
      </div>
      <el-table :data="records" empty-text="还没有积分记录">
        <el-table-column prop="pointsTypeName" label="类型" width="120" />
        <el-table-column prop="points" label="积分" width="100">
          <template #default="{ row }">
            <span :class="['points-delta', { negative: row.points < 0 }]">
              {{ row.points > 0 ? '+' : '' }}{{ row.points }}
            </span>
          </template>
        </el-table-column>
        <el-table-column prop="bizDate" label="业务日期" width="130" />
        <el-table-column prop="remark" label="备注" min-width="180" />
        <el-table-column prop="createTime" label="时间" min-width="170" />
      </el-table>
      <div style="display: flex; justify-content: flex-end; margin-top: 16px">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="page.total"
          @current-change="loadRecords"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
import {
  ElButton, ElMessage, ElOption, ElPagination, ElSelect, ElTable,
  ElTableColumn
} from 'element-plus'
// 积分与签到页组件职责：展示今日积分、连续签到与本月签到日历，并按类型分页查看积分流水。
// 关键状态：today（今日积分）、signInfo（本月签到信息与连续天数）、records（积分流水）、
// type（流水类型过滤：1 运动积分、2 签到、4 调整）、page（分页参数）、signing（签到中）。
import { computed, onMounted, reactive, ref } from 'vue'
import { getPointsRecords, getSignRecords, getTodayPoints, sign } from '../api'

const today = ref({ totalPoints: 0 })
const signInfo = ref({ signedDays: [], continuousDays: 0 })
const records = ref([])
const type = ref(null)
const signing = ref(false)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

// 星期表头，与 calendarCells 的 7 列对齐（0 = 周日）
const weekLabels = ['日', '一', '二', '三', '四', '五', '六']

// 生成当前月份字符串 YYYY-MM，用于查询本月签到记录
function currentMonth() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

// 本月签到网格：按星期对齐铺满整月，标记已签到 / 未签到 / 今天，
// 让用户一眼看出哪天打了卡、哪天漏了，而不是只看一串已签日期。
const calendarCells = computed(() => {
  const [year, month] = (signInfo.value.month || currentMonth()).split('-').map(Number)
  // getDay() 返回 0（周日）到 6（周六），用于计算月初前的空白格数
  const firstWeekday = new Date(year, month - 1, 1).getDay()
  // 下个月的第 0 天即当月最后一天，避免手写大小月判断
  const monthDays = new Date(year, month, 0).getDate()
  const signed = new Set(signInfo.value.signedDays || [])
  const now = new Date()
  const isCurrentMonth = now.getFullYear() === year && now.getMonth() + 1 === month
  const cells = []
  for (let i = 0; i < firstWeekday; i++) {
    cells.push({ key: `blank-${i}`, blank: true })
  }
  for (let day = 1; day <= monthDays; day++) {
    cells.push({
      key: day,
      day,
      signed: signed.has(day),
      // 只有当前月才标记今天与未来；查历史月时全部按已过去处理
      today: isCurrentMonth && day === now.getDate(),
      future: isCurrentMonth && day > now.getDate()
    })
  }
  return cells
})

// 当前月份已过去的自然日数量，用于计算「截至今天」的签到完成率
const elapsedDays = computed(() => {
  const [year, month] = (signInfo.value.month || currentMonth()).split('-').map(Number)
  const now = new Date()
  const isCurrentMonth = now.getFullYear() === year && now.getMonth() + 1 === month
  return isCurrentMonth ? now.getDate() : new Date(year, month, 0).getDate()
})

const signedCount = computed(() => signInfo.value.signedDays?.length || 0)
const signRate = computed(() => (elapsedDays.value ? Math.round((signedCount.value / elapsedDays.value) * 100) : 0))
const signedToday = computed(() => {
  const [year, month] = (signInfo.value.month || currentMonth()).split('-').map(Number)
  const now = new Date()
  return now.getFullYear() === year && now.getMonth() + 1 === month && (signInfo.value.signedDays || []).includes(now.getDate())
})

// 加载今日积分与本月签到概况：两个接口互不依赖，并行发出
async function loadToday() {
  const [todayData, signData] = await Promise.all([
    getTodayPoints(),
    getSignRecords(currentMonth())
  ])
  today.value = todayData
  signInfo.value = signData
}

// 分页加载积分流水；未选择类型时不传 type，由后端返回全部
async function loadRecords() {
  const data = await getPointsRecords({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    type: type.value || undefined
  })
  records.value = data?.list || []
  page.total = data?.total || 0
}

// 每日签到：成功后回到第 1 页并同时刷新签到概况与积分流水
async function doSign() {
  if (signedToday.value) return
  signing.value = true
  try {
    const res = await sign()
    ElMessage.success(`签到成功，获得 ${res.totalPoints} 积分`)
    await loadToday()
    page.pageNo = 1
    await loadRecords()
  } finally {
    signing.value = false
  }
}

onMounted(async () => {
  // 首屏三块数据互不依赖，并行拉取：总耗时从「三者之和」降为「最慢的那一个」
  await Promise.all([loadToday(), loadRecords()])
})
</script>

<style scoped>
.sign-button.is-disabled {
  background: var(--color-primary-soft) !important;
  border-color: var(--color-border-strong) !important;
  color: var(--color-primary) !important;
  opacity: 1;
}
/* 签到面板采用「日历 + 节奏洞察」双栏，右侧用真实签到数据承接留白。 */
.sign-panel {
  margin-bottom: 24px;
}
.sign-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(260px, 0.7fr);
  gap: clamp(24px, 3vw, 44px);
  align-items: stretch;
}
.sign-calendar {
  min-width: 0;
}
.sign-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 24px;
}
.section-kicker {
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.15em;
}
.sign-head h3 {
  margin: 6px 0 0;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 25px;
  font-weight: 600;
  letter-spacing: -0.04em;
}
.sign-month {
  color: var(--color-muted);
  font-size: 12px;
}
.sign-insight {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 28px 24px;
  background: var(--color-primary-deep);
  border-radius: var(--radius-md);
  color: var(--color-on-dark);
  text-align: center;
}
.sign-insight .section-kicker {
  color: var(--color-accent);
}
.sign-ring {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  width: 168px;
  height: 168px;
  margin: 22px 0 18px;
  border-radius: 50%;
  background: conic-gradient(var(--color-accent) var(--sign-progress), rgba(247, 244, 233, 0.1) 0);
}
.sign-ring::before {
  content: "";
  position: absolute;
  width: 136px;
  height: 136px;
  background: var(--color-primary-deep);
  border-radius: 50%;
}
.sign-ring strong,
.sign-ring span {
  position: relative;
  z-index: 1;
}
.sign-ring strong {
  font-family: var(--font-display);
  font-size: 50px;
  font-variant-numeric: tabular-nums;
  line-height: 1;
  letter-spacing: -0.05em;
}
.sign-ring strong small,
.sign-streak strong small {
  margin-left: 3px;
  font-size: 14px;
  letter-spacing: 0;
}
.sign-ring span {
  margin-top: 6px;
  color: var(--color-on-dark-muted);
  font-size: 10px;
  letter-spacing: 0.08em;
}
.sign-progress-copy strong,
.sign-progress-copy span {
  display: block;
}
.sign-progress-copy strong {
  font-family: var(--font-display);
  font-size: 20px;
  font-variant-numeric: tabular-nums;
}
.sign-progress-copy span {
  color: var(--color-on-dark-muted);
  font-size: 11px;
}
.sign-streak {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  width: 100%;
  margin-top: 20px;
  padding: 14px 0;
  border-top: 1px solid rgba(247, 244, 233, 0.14);
  border-bottom: 1px solid rgba(247, 244, 233, 0.14);
}
.sign-streak span {
  color: var(--color-on-dark-muted);
  font-size: 11px;
}
.sign-streak strong {
  color: var(--color-accent);
  font-family: var(--font-display);
  font-size: 26px;
  font-variant-numeric: tabular-nums;
}
.sign-insight p {
  margin: 16px 0 0;
  color: var(--color-on-dark-muted);
  font-size: 11px;
  line-height: 1.8;
}
.points-delta {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: 17px;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
}
.points-delta.negative {
  color: var(--color-danger);
}
.sign-week,
.sign-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 8px;
  max-width: none;
}
.sign-week {
  margin-bottom: 8px;
}
.sign-week span {
  color: var(--color-muted);
  font-family: var(--font-display);
  font-size: 11px;
  text-align: center;
}
.sign-cell {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 56px;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  color: var(--color-muted);
  font-family: var(--font-display);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.sign-cell.is-blank {
  background: transparent;
  border-color: transparent;
}
.sign-cell.is-missed {
  background: transparent;
  border-style: dashed;
  color: var(--color-muted);
}
.sign-cell.is-signed {
  background: var(--color-primary);
  border-color: var(--color-primary);
  color: var(--color-on-dark);
  box-shadow: inset 0 -3px var(--color-accent);
}
.sign-cell.is-signed span::after {
  content: "✓";
  margin-left: 4px;
  color: var(--color-accent);
  font-size: 10px;
}
.sign-cell.is-today {
  outline: 2px solid var(--color-accent);
  outline-offset: 2px;
}
.sign-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  margin-top: 20px;
  color: var(--color-muted);
  font-size: 12px;
}
.sign-legend span {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
.legend-dot {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
}
.legend-dot.signed {
  background: var(--color-primary);
  border: 1px solid var(--color-primary);
  box-shadow: inset 0 -2px var(--color-accent);
}
.legend-dot.missed {
  background: transparent;
  border: 1px dashed var(--color-border-strong);
}
.legend-dot.today {
  background: var(--color-surface-strong);
  border: 2px solid var(--color-accent);
}
@media (max-width: 900px) {
  .sign-layout {
    grid-template-columns: 1fr;
  }
  .sign-insight {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 0 24px;
    text-align: left;
  }
  .sign-insight .section-kicker,
  .sign-ring,
  .sign-insight p {
    grid-column: 1;
  }
  .sign-ring {
    margin: 18px 0 0;
  }
  .sign-progress-copy,
  .sign-streak {
    grid-column: 2;
  }
  .sign-progress-copy {
    align-self: end;
  }
  .sign-streak {
    align-self: start;
    margin-top: 14px;
  }
  .sign-insight p {
    margin-top: 16px;
  }
}
@media (max-width: 640px) {
  .sign-head {
    align-items: flex-start;
    flex-direction: column;
  }
  .sign-insight {
    display: flex;
    text-align: center;
  }
  .sign-ring {
    margin: 18px 0;
  }
  .sign-week,
  .sign-grid {
    gap: 5px;
  }
  .sign-cell {
    height: 44px;
    font-size: 12px;
  }
  .sign-cell.is-signed span::after {
    display: none;
  }
}
</style>
