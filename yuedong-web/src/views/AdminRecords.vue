<!--
  页面：运动记录（AdminRecords）。
  路由：/admin/records（需要登录且角色为管理员，见 router.js）。
  依赖接口：getAdminRecords（全量记录分页，只读）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">运动记录</h2>
        <div style="color: #64748b">查看全平台运动记录，按用户与提交时间筛选</div>
      </div>
    </div>

    <div class="admin-kpi-grid">
      <article class="admin-kpi is-dark">
        <span class="admin-kpi-label">全部记录</span>
        <strong class="admin-kpi-value">{{ page.total }}<small>条</small></strong>
        <span class="admin-kpi-note">当前筛选条件下的总量</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页记录</span>
        <strong class="admin-kpi-value">{{ recordStats.count }}<small>条</small></strong>
        <span class="admin-kpi-note">当前分页结果</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页运动时长</span>
        <strong class="admin-kpi-value">{{ recordStats.minutes }}<small>分钟</small></strong>
        <span class="admin-kpi-note">按记录时长累计</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">本页用户</span>
        <strong class="admin-kpi-value">{{ recordStats.users }}<small>人</small></strong>
        <span class="admin-kpi-note">去重后的用户数量</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">PLATFORM ACTIVITY</span>
          <h3>记录明细</h3>
        </div>
        <span>共 {{ page.total }} 条</span>
      </div>
      <div class="filter-panel">
        <el-input
          v-model="query.userId"
          placeholder="用户 ID"
          clearable
          style="width: 150px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-date-picker
          v-model="range"
          type="datetimerange"
          value-format="YYYY-MM-DD HH:mm:ss"
          start-placeholder="开始时间"
          end-placeholder="结束时间"
          style="width: 380px"
          @change="search"
        />
        <el-button type="success" @click="search">查询</el-button>
        <el-button @click="reset">重置</el-button>
      </div>
      <el-table :data="records" empty-text="没有运动记录">
        <el-table-column label="记录 ID" width="240">
          <template #default="{ row }"><span class="mono">{{ row.id }}</span></template>
        </el-table-column>
        <el-table-column prop="userId" label="用户 ID" width="100" />
        <el-table-column prop="userSportId" label="运动 ID" width="100" />
        <el-table-column prop="sportName" label="运动名称" min-width="140" />
        <el-table-column label="时长" width="120">
          <template #default="{ row }">{{ formatMinutes(row.duration) }} 分钟</template>
        </el-table-column>
        <el-table-column prop="submitTime" label="提交时间" min-width="170" />
      </el-table>
      <div class="table-pagination">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="page.total"
          @current-change="load"
        />
      </div>
    </section>
  </div>
</template>

<script setup>
import { ElButton, ElDatePicker, ElInput, ElPagination, ElTable, ElTableColumn } from 'element-plus'
// 管理端运动记录页职责：只读展示全量记录，支持按用户 ID 与时间范围筛选。
import { computed, onMounted, reactive, ref } from 'vue'
import { getAdminRecords } from '../api'

const records = ref([])
const query = reactive({ userId: '' })
const range = ref([])
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })
const recordStats = computed(() => ({
  count: records.value.length,
  minutes: records.value.reduce((sum, row) => sum + formatMinutes(row.duration), 0),
  users: new Set(records.value.map((row) => row.userId)).size
}))

// 秒转分钟展示
function formatMinutes(seconds) {
  return Math.max(1, Math.round((seconds || 0) / 60))
}

// 分页加载记录
async function load() {
  const data = await getAdminRecords({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    userId: query.userId ? query.userId.trim() : undefined,
    beginTime: range.value?.[0] || undefined,
    endTime: range.value?.[1] || undefined
  })
  records.value = data?.list || []
  page.total = data?.total || 0
}

// 条件变化后回到第 1 页查询
function search() {
  page.pageNo = 1
  load()
}

function reset() {
  query.userId = ''
  range.value = []
  search()
}

onMounted(load)
</script>

<style scoped>
.mono {
  white-space: nowrap;
}
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
</style>
