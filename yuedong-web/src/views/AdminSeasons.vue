<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">赛季管理</h2>
        <div style="color: #64748b">赛季决定总榜边界，建议按月或按季度创建</div>
      </div>
      <el-button type="success" @click="dialogVisible = true">创建赛季</el-button>
    </div>

    <div class="page-card">
      <el-table :data="seasons" empty-text="还没有赛季">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="name" label="赛季名称" min-width="180" />
        <el-table-column prop="beginDate" label="开始日期" width="130" />
        <el-table-column prop="endDate" label="结束日期" width="130" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'info'" size="small">
              {{ row.status === 1 ? '进行中' : row.status === 0 ? '未开始' : '已结束' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button v-if="row.status === 1" text type="danger" @click="close(row)">结束</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogVisible" title="创建赛季" width="420px">
      <el-form label-width="90px">
        <el-form-item label="名称">
          <el-input v-model="form.name" placeholder="例如：2026年12月赛季" />
        </el-form-item>
        <el-form-item label="开始日期">
          <el-date-picker v-model="form.beginDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="结束日期">
          <el-date-picker v-model="form.endDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="success" :loading="saving" @click="submit">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { closeSeason, createSeason, getAdminSeasons } from '../api'

const seasons = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const form = reactive({ name: '', beginDate: '', endDate: '' })

async function load() {
  seasons.value = await getAdminSeasons()
}

async function submit() {
  if (!form.name || !form.beginDate || !form.endDate) {
    ElMessage.warning('请填写完整')
    return
  }
  saving.value = true
  try {
    await createSeason({ ...form })
    ElMessage.success('创建成功')
    dialogVisible.value = false
    form.name = ''
    form.beginDate = ''
    form.endDate = ''
    await load()
  } finally {
    saving.value = false
  }
}

async function close(row) {
  await closeSeason(row.id)
  ElMessage.success('赛季已结束')
  await load()
}

onMounted(load)
</script>
