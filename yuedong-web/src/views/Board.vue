<!--
  页面：赛季总榜（Board）。
  路由：/board（游客也可浏览，未标记 auth；页面内部按登录态决定是否查询个人排名）。
  依赖接口：getSeasons（赛季列表）、getBoard（总分榜分页）、getMyRank（我的排名，仅登录时调用）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">赛季总榜</h2>
        <div style="color: #64748b">每一次运动积分，都会累积到赛季排名</div>
      </div>
      <el-select v-model="seasonId" style="width: 220px" @change="load">
        <el-option v-for="s in seasons" :key="s.id" :label="s.name" :value="s.id" />
      </el-select>
    </div>

    <div class="stat-grid">
      <div class="stat-card">
        <div class="stat-label">我的排名</div>
        <div class="stat-value orange">{{ board.myRank || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">我的赛季积分</div>
        <div class="stat-value">{{ board.myPoints || 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">当前赛季</div>
        <div class="stat-value blue" style="font-size: 22px">{{ board.seasonName || '-' }}</div>
      </div>
    </div>

    <div class="page-card">
      <el-table :data="board.list" :row-class-name="rowClass" empty-text="榜单还没有数据">
        <el-table-column label="名次" width="100">
          <template #default="{ row }">
            <span :class="['top3', 'rank-' + row.rank]">{{ row.rank }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="nickname" label="用户" min-width="180" />
        <el-table-column prop="points" label="积分" width="120" />
      </el-table>
      <div style="display: flex; justify-content: flex-end; margin-top: 16px">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="board.total || 0"
          @current-change="load"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
// 赛季总榜组件职责：按赛季分页展示总分榜，并在登录时显示我的排名与赛季积分。
// 关键状态：seasons（赛季列表）、seasonId（当前选中赛季，空表示默认赛季）、
// board（榜单数据，含 list/total 与 myRank/myPoints）、page（分页参数）。
import { onMounted, reactive, ref } from 'vue'
import { getBoard, getMyRank, getSeasons } from '../api'
import { useAuthStore } from '../store'

const auth = useAuthStore()
const seasons = ref([])
const seasonId = ref(null)
const board = ref({ list: [], total: 0, pages: 0, myRank: 0, myPoints: 0 })
const page = reactive({ pageNo: 1, pageSize: 10 })

// 给表格行加类名：当前登录用户所在行高亮（样式由全局 my-row 定义）
function rowClass({ row }) {
  return row.userId === auth.user?.id ? 'my-row' : ''
}

// 加载指定赛季的榜单；已登录时再查我的排名，失败不影响公开榜单展示
async function load() {
  board.value = await getBoard({
    seasonId: seasonId.value || undefined,
    pageNo: page.pageNo,
    pageSize: page.pageSize
  })
  if (auth.token) {
    try {
      const mine = await getMyRank(seasonId.value || undefined)
      board.value.myRank = mine.myRank
      board.value.myPoints = mine.myPoints
    } catch (e) {
      // 公开榜单不强制登录
    }
  }
}

// 初始化：加载赛季列表，优先选中进行中（status === 1）的赛季，否则取第一个，再加载榜单
onMounted(async () => {
  seasons.value = await getSeasons()
  seasonId.value = seasons.value.find((s) => s.status === 1)?.id || seasons.value[0]?.id
  await load()
})
</script>
