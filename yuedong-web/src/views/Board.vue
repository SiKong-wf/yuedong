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
import { onMounted, reactive, ref } from 'vue'
import { getBoard, getMyRank, getSeasons } from '../api'
import { useAuthStore } from '../store'

const auth = useAuthStore()
const seasons = ref([])
const seasonId = ref(null)
const board = ref({ list: [], total: 0, pages: 0, myRank: 0, myPoints: 0 })
const page = reactive({ pageNo: 1, pageSize: 10 })

function rowClass({ row }) {
  return row.userId === auth.user?.id ? 'my-row' : ''
}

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

onMounted(async () => {
  seasons.value = await getSeasons()
  seasonId.value = seasons.value.find((s) => s.status === 1)?.id || seasons.value[0]?.id
  await load()
})
</script>
