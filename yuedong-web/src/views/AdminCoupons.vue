<!--
  页面：优惠券管理（AdminCoupons）。
  路由：/admin/coupons（需要登录且角色为管理员，见 router.js）。
  依赖接口：getAdminCoupons（券列表）、saveCoupon（创建）、issueCoupon（开始发放）、pauseCoupon（暂停发放）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">优惠券管理</h2>
        <div style="color: #64748b">创建优惠券并控制发放状态</div>
      </div>
      <el-button type="success" @click="openCreate">新增优惠券</el-button>
    </div>

    <div class="page-card">
      <el-table :data="coupons" empty-text="还没有优惠券">
        <el-table-column prop="name" label="名称" min-width="150" />
        <el-table-column label="规则" min-width="160">
          <template #default="{ row }">{{ couponText(row) }}</template>
        </el-table-column>
        <el-table-column label="发放/总量" width="120">
          <template #default="{ row }">{{ row.issueNum }} / {{ row.totalNum }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="180">
          <template #default="{ row }">
            <el-button v-if="row.status !== 3" text type="success" @click="issue(row)">开始发放</el-button>
            <el-button v-if="row.status === 3" text type="danger" @click="pause(row)">暂停</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dialogVisible" title="新增优惠券" width="560px">
      <el-form :model="form" label-width="110px">
        <el-form-item label="名称">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="优惠类型">
          <el-select v-model="form.discountType" style="width: 100%">
            <el-option label="满减" :value="4" />
            <el-option label="无门槛" :value="3" />
            <el-option label="折扣" :value="2" />
            <el-option label="每满减" :value="1" />
          </el-select>
        </el-form-item>
        <el-form-item :label="form.discountType === 2 ? '折扣(80=8折)' : '优惠值(元)'">
          <el-input-number v-model="form.discountValue" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="门槛(元)">
          <el-input-number v-model="form.thresholdYuan" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="最高优惠(元)">
          <el-input-number v-model="form.maxDiscountYuan" :min="0" style="width: 100%" />
        </el-form-item>
        <el-form-item label="发放总量">
          <el-input-number v-model="form.totalNum" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="每人限领">
          <el-input-number v-model="form.userLimit" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="有效天数">
          <el-input-number v-model="form.termDays" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="发放开始">
          <el-date-picker v-model="form.issueBeginTime" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" style="width: 100%" />
        </el-form-item>
        <el-form-item label="发放结束">
          <el-date-picker v-model="form.issueEndTime" type="datetime" value-format="YYYY-MM-DD HH:mm:ss" style="width: 100%" />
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
// 优惠券管理组件职责：创建优惠券并控制发放状态（开始发放 / 暂停）。
// 关键状态：coupons（券列表）、form（创建表单：优惠类型、优惠值、门槛、总量、限领、有效天数、发放时段）、
// dialogVisible/saving（弹窗与提交状态）。
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getAdminCoupons, issueCoupon, pauseCoupon, saveCoupon } from '../api'

const coupons = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const form = reactive({
  name: '',
  discountType: 4,
  discountValue: 0,
  thresholdYuan: 0,
  maxDiscountYuan: 0,
  totalNum: 100,
  userLimit: 1,
  termDays: 30,
  issueBeginTime: '',
  issueEndTime: ''
})

// 金额格式化：分转元
function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

// 优惠券规则文案：discountType 4 满减、3 无门槛、2 折扣、其余按每满减展示
function couponText(c) {
  if (c.discountType === 4) return `满${yuan(c.thresholdAmount)}减${yuan(c.discountValue)}`
  if (c.discountType === 3) return `无门槛减${yuan(c.discountValue)}`
  if (c.discountType === 2) return `${c.discountValue / 10}折`
  return `每满${yuan(c.thresholdAmount)}减${yuan(c.discountValue)}`
}

// 券状态文案映射：1 待发放、2 未开始、3 发放中、4 已结束、5 暂停
function statusText(value) {
  return { 1: '待发放', 2: '未开始', 3: '发放中', 4: '已结束', 5: '暂停' }[value] || '-'
}

// 券状态标签颜色：发放中绿色、暂停红色、待发放橙色，其余灰色
function statusType(value) {
  return { 3: 'success', 5: 'danger', 1: 'warning' }[value] || 'info'
}

// 重置创建表单为默认值
function reset() {
  form.name = ''
  form.discountType = 4
  form.discountValue = 0
  form.thresholdYuan = 0
  form.maxDiscountYuan = 0
  form.totalNum = 100
  form.userLimit = 1
  form.termDays = 30
  form.issueBeginTime = ''
  form.issueEndTime = ''
}

// 打开新增弹窗
function openCreate() {
  reset()
  dialogVisible.value = true
}

// 加载全部优惠券（数量较少，未做分页）
async function load() {
  coupons.value = await getAdminCoupons()
}

// 创建优惠券：折扣类型（discountType = 2）的 discountValue 原样提交（如 80 表示 8 折），
// 其余金额类字段由元换算为分；创建后状态置为 3（发放中），时间留空提交 null
async function submit() {
  saving.value = true
  try {
    const isRate = form.discountType === 2
    await saveCoupon({
      name: form.name,
      discountType: form.discountType,
      discountValue: isRate ? form.discountValue : Math.round(form.discountValue * 100),
      thresholdAmount: Math.round(form.thresholdYuan * 100),
      maxDiscountAmount: Math.round(form.maxDiscountYuan * 100),
      totalNum: form.totalNum,
      userLimit: form.userLimit,
      termDays: form.termDays,
      issueBeginTime: form.issueBeginTime || null,
      issueEndTime: form.issueEndTime || null,
      status: 3
    })
    ElMessage.success('创建成功')
    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

// 开始发放：把券置为发放中，用户端即可领取
async function issue(row) {
  await issueCoupon(row.id)
  ElMessage.success('已开始发放')
  await load()
}

// 暂停发放：停止用户领取，已领取的券不受影响
async function pause(row) {
  await pauseCoupon(row.id)
  ElMessage.success('已暂停')
  await load()
}

onMounted(load)
</script>
