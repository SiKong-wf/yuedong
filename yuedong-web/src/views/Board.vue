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
        <div class="stat-value orange">{{ myRankDisplay }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">我的赛季积分</div>
        <div class="stat-value">{{ myPointsDisplay }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">当前赛季</div>
        <div class="stat-value blue" style="font-size: 22px">{{ board.seasonName || '-' }}</div>
      </div>
    </div>

    <div v-if="podium.length" class="podium-grid" :class="{ 'is-single': podium.length === 1 }">
      <article v-for="item in podium" :key="item.userId" :class="['podium-card', `rank-${item.rank}`]">
        <span class="podium-rank">0{{ item.rank }}</span>
        <span class="podium-avatar">{{ initial(item.nickname) }}</span>
        <span class="podium-person">
          <strong>{{ item.nickname || '匿名运动者' }}</strong>
          <small>赛季积分</small>
        </span>
        <strong class="podium-points">{{ item.points }}<small>PTS</small></strong>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">FULL RANKING</span>
          <h3>完整排名</h3>
        </div>
        <span>共 {{ board.total || 0 }} 位运动者</span>
      </div>
      <el-table :data="board.list" :row-class-name="rowClass" empty-text="榜单还没有数据">
        <el-table-column label="名次" width="100">
          <template #default="{ row }">
            <span :class="['top3', 'rank-' + row.rank]">{{ row.rank }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="nickname" label="用户" min-width="180" />
        <el-table-column prop="points" label="积分" width="120" />
      </el-table>
      <div class="table-pagination">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="board.total || 0"
          @current-change="load"
        />
      </div>
    </section>
  </div>
</template>

<script setup>
import { ElOption, ElPagination, ElSelect, ElTable, ElTableColumn } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { getBoard, getMyRank, getSeasons } from '../api'
import { useAuthStore } from '../store'

const auth = useAuthStore()
const seasons = ref([])
const seasonId = ref(null)
const board = ref({ list: [], total: 0, pages: 0, myRank: 0, myPoints: 0 })
const page = reactive({ pageNo: 1, pageSize: 10 })

// 第一页前三名进入领奖台；翻页后不展示，避免把第二页开头误当成前三名
const podium = computed(() => (page.pageNo === 1 ? (board.value.list || []).slice(0, 3) : []))
const isArchived = computed(() => seasons.value.find((s) => s.id === seasonId.value)?.status === 2)
const myRankDisplay = computed(() => (board.value.myRank ? board.value.myRank : isArchived.value ? '未上榜' : 0))
const myPointsDisplay = computed(() => (isArchived.value && !board.value.myRank ? '--' : board.value.myPoints || 0))

function initial(name) {
  return (name || '?').trim().charAt(0).toUpperCase()
}

// 当前登录用户行高亮，样式定义在全局 styles.css 的 .my-row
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
  seasonId.value = board.value.seasonId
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

// seasonId 留空由后端决定默认赛季，load() 完成后再回填下拉框选中值
onMounted(async () => {
  seasons.value = await getSeasons()
  seasonId.value = undefined
  await load()
})
</script>

<style scoped>
.podium-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 24px;
}
.podium-grid.is-single {
  grid-template-columns: 1fr;
}
.podium-card {
  position: relative;
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  min-height: 118px;
  padding: 22px;
  overflow: hidden;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.podium-card.rank-1 {
  background: var(--color-primary-deep);
  border-color: var(--color-primary-deep);
  color: var(--color-on-dark);
}
.podium-card.rank-2,
.podium-card.rank-3 {
  border-top: 3px solid var(--color-border-strong);
}
.podium-rank {
  align-self: start;
  color: var(--color-border-strong);
  font-family: var(--font-display);
  font-size: 12px;
  font-weight: 700;
}
.rank-1 .podium-rank {
  color: var(--color-accent);
}
.podium-avatar {
  display: grid;
  place-items: center;
  width: 46px;
  height: 46px;
  background: var(--color-primary-soft);
  border-radius: 50%;
  color: var(--color-primary);
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 600;
}
.rank-1 .podium-avatar {
  background: var(--color-accent);
  color: var(--color-primary-deep);
}
.podium-person {
  min-width: 0;
}
.podium-person strong,
.podium-person small {
  display: block;
}
.podium-person strong {
  overflow: hidden;
  font-size: 14px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.podium-person small {
  margin-top: 3px;
  color: var(--color-muted);
  font-size: 10px;
}
.rank-1 .podium-person small {
  color: var(--color-on-dark-muted);
}
.podium-points {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: 30px;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.04em;
}
.rank-1 .podium-points {
  color: var(--color-on-dark);
}
.podium-points small {
  margin-left: 5px;
  color: var(--color-muted);
  font-size: 9px;
  letter-spacing: 0.08em;
}
.rank-1 .podium-points small {
  color: var(--color-on-dark-muted);
}
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
@media (max-width: 900px) {
  .podium-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 520px) {
  .podium-card {
    grid-template-columns: auto auto minmax(0, 1fr);
  }
  .podium-points {
    grid-column: 1 / -1;
    font-size: 34px;
  }
}
</style>
