<!--
  页面：积分规则管理（AdminRules）。
  路由：/admin/rules（需要登录且角色为管理员，见 router.js）。
  依赖接口：getRules（规则列表）、getSportTypes（运动类型字典）、saveRule（新增）、updateRule（更新）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">积分规则</h2>
        <div style="color: #64748b">管理员配置每种运动的单位积分和每日上限</div>
      </div>
      <el-button type="success" @click="openCreate">新增规则</el-button>
    </div>

    <div class="page-card">
      <el-table :data="rules" empty-text="还没有配置规则">
        <el-table-column prop="sportType" label="运动类型" width="120">
          <template #default="{ row }">{{ typeName(row.sportType) }}</template>
        </el-table-column>
        <el-table-column label="计分规则" min-width="180">
          <template #default="{ row }">
            每 {{ row.unitValue }} {{ row.unit }} +{{ row.pointsPerUnit }} 分
          </template>
        </el-table-column>
        <el-table-column prop="singleCap" label="单次上限" width="110" />
        <el-table-column prop="dailyCap" label="每日上限" width="110" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'info'" size="small">
              {{ row.status === 1 ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="160" />
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button text type="primary" @click="openEdit(row)">编辑</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogVisible" :title="form.id ? '编辑规则' : '新增规则'" width="520px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="运动类型">
          <el-select v-model="form.sportType" :disabled="!!form.id" style="width: 100%">
            <el-option v-for="t in types" :key="t.id" :label="t.name" :value="t.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="单位">
          <el-select v-model="form.unit" style="width: 100%">
            <el-option label="公里 KM" value="KM" />
            <el-option label="分钟 MIN" value="MIN" />
          </el-select>
        </el-form-item>
        <el-form-item label="每多少单位">
          <el-input-number v-model="form.unitValue" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="每单位积分">
          <el-input-number v-model="form.pointsPerUnit" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="单次上限">
          <el-input-number v-model="form.singleCap" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="每日上限">
          <el-input-number v-model="form.dailyCap" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="状态">
          <el-switch v-model="form.status" :active-value="1" :inactive-value="0" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" placeholder="例如：每 1km +2 分" />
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
// 积分规则管理组件职责：维护每种运动的计分单位、单位积分与单次/每日上限。
// 关键状态：rules（规则列表）、types（运动类型字典）、form（规则表单，id 为空表示新增）、
// dialogVisible/saving（弹窗与提交状态）。
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getRules, getSportTypes, saveRule, updateRule } from '../api'

const rules = ref([])
const types = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const form = reactive({
  id: null,
  sportType: 1,
  unit: 'KM',
  unitValue: 1,
  pointsPerUnit: 1,
  singleCap: 20,
  dailyCap: 50,
  status: 1,
  remark: ''
})

// 由运动类型 id 取名称，字典缺失时回退为「类型{id}」
function typeName(id) {
  return types.value.find((t) => t.id === id)?.name || `类型${id}`
}

// 重置为默认规则（新增前调用），运动类型优先取字典第一项
function reset() {
  form.id = null
  form.sportType = types.value[0]?.id || 1
  form.unit = 'KM'
  form.unitValue = 1
  form.pointsPerUnit = 1
  form.singleCap = 20
  form.dailyCap = 50
  form.status = 1
  form.remark = ''
}

// 打开新增弹窗
function openCreate() {
  reset()
  dialogVisible.value = true
}

// 打开编辑弹窗：把当前行数据整体填入表单（保留 id 用于区分更新）
function openEdit(row) {
  Object.assign(form, row)
  dialogVisible.value = true
}

// 加载全部规则（规则数量少，未做分页）
async function load() {
  rules.value = await getRules()
}

// 保存：表单去掉 id 后作为请求体，有 id 走更新、无 id 走新增
async function submit() {
  saving.value = true
  try {
    const payload = { ...form }
    delete payload.id
    if (form.id) {
      await updateRule(form.id, payload)
    } else {
      await saveRule(payload)
    }
    ElMessage.success('保存成功')
    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  types.value = await getSportTypes()
  await load()
})
</script>
