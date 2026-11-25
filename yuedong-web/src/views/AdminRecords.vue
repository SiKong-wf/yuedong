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
      <div style="display: flex; gap: 12px; align-items: center">
        <el-input
          v-model="query.userId"
          placeholder="用户 ID"
          clearable
          style="width: 130px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-date-picker
          v-model="range"
          type="datetimerange"
          value-format="YYYY-MM-DD HH:mm:ss"
          start-placeholder="开始时间"
          end-placeholder="结束时间"
          style="width: 360px"
          @change="search"
        />
        <el-button type="success" @click="search">查询</el-button>
      </div>
    </div>

    <div class="page-card">
      <el-table :data="records" empty-text="没有运动记录">
        <el-table-column prop="id" label="记录 ID" width="180" />
        <el-table-column prop="userId" label="用户 ID" width="110" />
        <el-table-column prop="userSportId" label="运动 ID" width="110" />
        <el-table-column prop="sportName" label="运动名称" min-width="140" />
        <el-table-column label="时长" width="120">
          <template #default="{ row }">{{ formatMinutes(row.duration) }} 分钟</template>
        </el-table-column>
        <el-table-column prop="submitTime" label="提交时间" min-width="170" />
      </el-table>
      <div style="display: flex; justify-content: flex-end; margin-top: 16px">
        <el-pagination
          v-model:current-page="page.pageNo"
          v-model:page-size="page.pageSize"
          layout="total, prev, pager, next"
          :total="page.total"
          @current-change="load"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
// 管理端运动记录页职责：只读展示全量记录，支持按用户 ID 与时间范围筛选。
import { onMounted, reactive, ref } from 'vue'
import { getAdminRecords } from '../api'

const records = ref([])
const query = reactive({ userId: '' })
const range = ref([])
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

// 秒转分钟展示
function formatMinutes(seconds) {
  return Math.max(1, Math.round((seconds || 0) / 60))
}

// 分页加载记录
async function load() {
  const data = await getAdminRecords({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    userId: query.userId ? Number(query.userId) : undefined,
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

onMounted(load)
</script>
