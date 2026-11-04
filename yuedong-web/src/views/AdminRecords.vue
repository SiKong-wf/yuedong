<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">运动记录审核</h2>
        <div style="color: #64748b">审核异常记录，判定无效会异步扣回积分</div>
      </div>
      <el-select v-model="status" clearable placeholder="全部状态" style="width: 150px" @change="load">
        <el-option label="待计算" :value="0" />
        <el-option label="已计分" :value="1" />
        <el-option label="审核中" :value="2" />
        <el-option label="已失效" :value="3" />
      </el-select>
    </div>

    <div class="page-card">
      <el-table :data="records" empty-text="没有运动记录">
        <el-table-column prop="userId" label="用户id" width="100" />
        <el-table-column prop="sportTypeName" label="运动" width="100" />
        <el-table-column label="距离/时长" width="170">
          <template #default="{ row }">
            {{ row.distance || 0 }} 米 / {{ Math.round((row.duration || 0) / 60) }} 分钟
          </template>
        </el-table-column>
        <el-table-column prop="points" label="原始积分" width="100" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="startTime" label="开始时间" min-width="170" />
        <el-table-column prop="clientRecordNo" label="客户端记录号" min-width="200" />
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button text type="warning" @click="openAudit(row)">审核</el-button>
          </template>
        </el-table-column>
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

    <el-dialog v-model="dialogVisible" title="审核运动记录" width="480px">
      <div style="margin-bottom: 16px; color: #64748b">
        记录 id：{{ current?.id }}，原始积分：{{ current?.points }}
      </div>
      <el-form label-width="80px">
        <el-form-item label="审核结果">
          <el-radio-group v-model="audit.action">
            <el-radio :value="1">通过</el-radio>
            <el-radio :value="2">判定无效</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="原因">
          <el-input v-model="audit.reason" type="textarea" :rows="3" placeholder="判定无效时填写原因" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="warning" :loading="saving" @click="submit">提交</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { auditRecord, getAdminRecords } from '../api'

const records = ref([])
const status = ref(null)
const current = ref(null)
const dialogVisible = ref(false)
const saving = ref(false)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })
const audit = reactive({ action: 1, reason: '' })

function statusText(value) {
  return { 0: '待计算', 1: '已计分', 2: '审核中', 3: '已失效' }[value] || '-'
}

function statusType(value) {
  return { 1: 'success', 2: 'warning', 3: 'danger' }[value] || 'info'
}

async function load() {
  const data = await getAdminRecords({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    status: status.value ?? undefined
  })
  records.value = data?.list || []
  page.total = data?.total || 0
}

function openAudit(row) {
  current.value = row
  audit.action = 1
  audit.reason = ''
  dialogVisible.value = true
}

async function submit() {
  saving.value = true
  try {
    await auditRecord(current.value.id, { ...audit })
    ElMessage.success('审核完成，积分和榜单会异步修正')
    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
