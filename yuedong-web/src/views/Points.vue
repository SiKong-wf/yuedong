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
      <el-button type="warning" :loading="signing" @click="doSign">每日签到</el-button>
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

    <div class="page-card" style="margin-bottom: 18px">
      <div class="toolbar">
        <h3 style="margin: 0">本月签到</h3>
        <span style="color: #64748b">
          {{ signInfo.month }} · 已签 {{ signInfo.signedDays?.length || 0 }} 天
        </span>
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
            <span :style="{ color: row.points < 0 ? '#dc2626' : '#16a34a', fontWeight: 700 }">
              {{ row.points }}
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
// 积分与签到页组件职责：展示今日积分、连续签到与本月签到日历，并按类型分页查看积分流水。
// 关键状态：today（今日积分）、signInfo（本月签到信息与连续天数）、records（积分流水）、
// type（流水类型过滤：1 运动积分、2 签到、4 调整）、page（分页参数）、signing（签到中）。
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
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
/* 本月签到网格：7 列对齐星期，宽度收敛到 460px 让格子接近正方形 */
.sign-week,
.sign-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 6px;
  max-width: 460px;
}
.sign-week {
  margin-bottom: 6px;
}
.sign-week span {
  text-align: center;
  font-size: 12px;
  color: #94a3b8;
}
.sign-cell {
  height: 52px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid transparent;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 500;
  background: #f8fafc;
  color: #cbd5e1;
}
.sign-cell.is-blank {
  background: transparent;
}
.sign-cell.is-missed {
  background: #fff;
  border-color: #e2e8f0;
  color: #94a3b8;
}
.sign-cell.is-signed {
  background: #e1f5ee;
  border-color: #a7e0cb;
  color: #0f6e56;
}
.sign-cell.is-today {
  box-shadow: inset 0 0 0 1px #f59e0b;
}
.sign-cell.is-signed.is-today {
  box-shadow: inset 0 0 0 1px #0f6e56;
}
.sign-legend {
  display: flex;
  gap: 16px;
  margin-top: 14px;
  font-size: 12px;
  color: #64748b;
}
.sign-legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.legend-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 3px;
}
.legend-dot.signed {
  background: #e1f5ee;
  border: 1px solid #a7e0cb;
}
.legend-dot.missed {
  background: #fff;
  border: 1px solid #e2e8f0;
}
.legend-dot.today {
  background: #fff;
  border: 1px solid #f59e0b;
}
</style>
