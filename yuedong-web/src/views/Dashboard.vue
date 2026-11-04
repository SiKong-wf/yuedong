<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">今日概览</h2>
        <div style="color: #64748b">记录一次运动，让积分和排名动起来</div>
      </div>
      <div>
        <el-button type="success" @click="$router.push('/sport')">记录运动</el-button>
        <el-button type="warning" plain :loading="signing" @click="doSign">立即签到</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card">
        <div class="stat-label">今日积分</div>
        <div class="stat-value">{{ today.totalPoints || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">当前排名</div>
        <div class="stat-value orange">{{ rank.myRank || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">赛季积分</div>
        <div class="stat-value blue">{{ rank.myPoints || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">连续签到</div>
        <div class="stat-value">{{ signInfo.continuousDays || 0 }} 天</div>
      </div>
    </div>

    <div class="page-card">
      <div class="toolbar">
        <h3 style="margin: 0">最近运动</h3>
        <el-button text type="success" @click="$router.push('/sport')">查看全部</el-button>
      </div>
      <el-table :data="recent" empty-text="还没有运动记录">
        <el-table-column prop="sportTypeName" label="运动" width="100" />
        <el-table-column label="距离/时长" width="160">
          <template #default="{ row }">
            {{ row.distance || 0 }} 米 / {{ Math.round((row.duration || 0) / 60) }} 分钟
          </template>
        </el-table-column>
        <el-table-column prop="points" label="积分" width="90" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="startTime" label="时间" min-width="170" />
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getMyRank, getSignRecords, getSportRecords, getTodayPoints, sign } from '../api'

const today = ref({ totalPoints: 0, items: [] })
const rank = ref({ myRank: 0, myPoints: 0 })
const signInfo = ref({ continuousDays: 0 })
const recent = ref([])
const signing = ref(false)

function statusText(status) {
  return { 0: '待计算', 1: '已计分', 2: '审核中', 3: '已失效' }[status] || '-'
}

function statusType(status) {
  return { 1: 'success', 2: 'warning', 3: 'danger' }[status] || 'info'
}

async function load() {
  const [t, r, s, records] = await Promise.all([
    getTodayPoints(),
    getMyRank(),
    getSignRecords(),
    getSportRecords({ pageNo: 1, pageSize: 5 })
  ])
  today.value = t || { totalPoints: 0 }
  rank.value = r || { myRank: 0, myPoints: 0 }
  signInfo.value = s || { continuousDays: 0 }
  recent.value = records?.list || []
}

async function doSign() {
  signing.value = true
  try {
    const res = await sign()
    ElMessage.success(`签到成功，获得 ${res.totalPoints} 积分`)
    await load()
  } finally {
    signing.value = false
  }
}

onMounted(load)
</script>
