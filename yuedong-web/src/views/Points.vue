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
        <h3 style="margin: 0">本月签到记录</h3>
        <span style="color: #64748b">{{ signInfo.month }}</span>
      </div>
      <el-space wrap>
        <el-tag v-for="day in signInfo.signedDays || []" :key="day" type="success">
          {{ day }} 日
        </el-tag>
        <span v-if="!signInfo.signedDays?.length" style="color: #94a3b8">本月还没有签到</span>
      </el-space>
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
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getPointsRecords, getSignRecords, getTodayPoints, sign } from '../api'

const today = ref({ totalPoints: 0 })
const signInfo = ref({ signedDays: [], continuousDays: 0 })
const records = ref([])
const type = ref(null)
const signing = ref(false)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

// 生成当前月份字符串 YYYY-MM，用于查询本月签到记录
function currentMonth() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

// 加载顶部的今日积分与本月签到概况
async function loadToday() {
  today.value = await getTodayPoints()
  signInfo.value = await getSignRecords(currentMonth())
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
  await loadToday()
  await loadRecords()
})
</script>
