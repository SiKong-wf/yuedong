<!--
  页面：运动记录（SportRecords）。
  路由：/sport（需要登录，见 router.js）。
  依赖接口：getSportTypes（运动类型字典）、getSportRecords（分页列表）、
  createSportRecord（新增记录）、deleteSportRecord（删除即提交审核）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">运动记录</h2>
        <div style="color: #64748b">记录你的每一次运动，系统会自动计算积分</div>
      </div>
      <el-button type="success" @click="openCreate">记录运动</el-button>
    </div>

    <div class="page-card">
      <el-table :data="records" empty-text="还没有运动记录">
        <el-table-column prop="sportTypeName" label="运动类型" width="90" />
        <el-table-column label="距离/时长" width="150">
          <template #default="{ row }">
            {{ row.distance || 0 }} 米 / {{ Math.round((row.duration || 0) / 60) }} 分钟
          </template>
        </el-table-column>
        <el-table-column prop="points" label="积分" width="70" />
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="startTime" label="开始时间" min-width="150" />
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-button text type="danger" @click="remove(row)">删除</el-button>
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

    <el-dialog v-model="dialogVisible" title="记录运动" width="520px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="运动类型">
          <el-select v-model="form.sportType" placeholder="请选择" style="width: 100%">
            <el-option v-for="t in types" :key="t.id" :label="t.name" :value="t.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="距离(米)">
          <el-input-number v-model="form.distance" :min="0" :step="100" style="width: 100%" />
        </el-form-item>
        <el-form-item label="时长(分钟)">
          <el-input-number v-model="form.durationMinutes" :min="1" :step="5" style="width: 100%" />
        </el-form-item>
        <el-form-item label="卡路里">
          <el-input-number v-model="form.calories" :min="0" :step="10" style="width: 100%" />
        </el-form-item>
        <el-form-item label="开始时间">
          <el-date-picker
            v-model="form.startTime"
            type="datetime"
            value-format="YYYY-MM-DD HH:mm:ss"
            placeholder="选择开始时间"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="结束时间">
          <el-date-picker
            v-model="form.endTime"
            type="datetime"
            value-format="YYYY-MM-DD HH:mm:ss"
            placeholder="选择结束时间"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="success" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
// 运动记录页组件职责：分页展示本人运动记录，并提供新增与删除（转审核）操作。
// 关键状态：types（运动类型字典）、records（当前页数据）、page（分页参数与总数）、
// dialogVisible/saving（新增弹窗与提交状态）、form（新增表单，时长以分钟输入、提交时换算为秒）。
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createSportRecord, deleteSportRecord, getSportRecords, getSportTypes } from '../api'

const types = ref([])
const records = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

// 新增表单默认值；clientRecordNo 为客户端幂等号，避免重复提交产生多条记录
const form = reactive({
  sportType: 1,
  distance: 0,
  durationMinutes: 30,
  calories: 0,
  startTime: '',
  endTime: '',
  clientRecordNo: ''
})

// 运动记录状态文案映射：0 待计算、1 已计分、2 审核中、3 已失效
function statusText(status) {
  return { 0: '待计算', 1: '已计分', 2: '审核中', 3: '已失效' }[status] || '-'
}

// 状态对应的标签颜色：已计分绿色、审核中橙色、已失效红色，其余灰色
function statusType(status) {
  return { 1: 'success', 2: 'warning', 3: 'danger' }[status] || 'info'
}

// 重置表单，并为本次提交生成新的幂等号
function resetForm() {
  form.sportType = 1
  form.distance = 0
  form.durationMinutes = 30
  form.calories = 0
  form.startTime = ''
  form.endTime = ''
  form.clientRecordNo = crypto.randomUUID()
}

// 打开新增弹窗：先重置表单再显示
function openCreate() {
  resetForm()
  dialogVisible.value = true
}

// 按当前分页参数拉取记录列表，并回填总数用于分页组件
async function load() {
  const data = await getSportRecords({ pageNo: page.pageNo, pageSize: page.pageSize })
  records.value = data?.list || []
  page.total = data?.total || 0
}

// 提交新增记录：校验时间必填，把分钟换算为秒（duration），
// 固定 source=1（用户端录入）并带上幂等号；成功回到第 1 页刷新（积分由后端异步计算到账）
async function submit() {
  if (!form.startTime || !form.endTime) {
    ElMessage.warning('请选择开始和结束时间')
    return
  }
  saving.value = true
  try {
    await createSportRecord({
      sportType: form.sportType,
      distance: form.distance,
      duration: form.durationMinutes * 60,
      calories: form.calories,
      startTime: form.startTime,
      endTime: form.endTime,
      source: 1,
      clientRecordNo: form.clientRecordNo
    })
    ElMessage.success('记录成功，积分会异步到账')
    dialogVisible.value = false
    page.pageNo = 1
    await load()
  } finally {
    saving.value = false
  }
}

// 删除记录：二次确认后提交删除（后端转为审核，判定无效会异步扣回积分），随后刷新列表
async function remove(row) {
  await ElMessageBox.confirm('删除后进入审核，确定继续吗？', '提示', { type: 'warning' })
  await deleteSportRecord(row.id)
  ElMessage.success('已提交审核')
  await load()
}

onMounted(async () => {
  types.value = await getSportTypes()
  await load()
})
</script>
