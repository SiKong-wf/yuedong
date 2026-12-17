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

    <div class="admin-kpi-grid">
      <article class="admin-kpi is-dark">
        <span class="admin-kpi-label">全部优惠券</span>
        <strong class="admin-kpi-value">{{ coupons.length }}<small>种</small></strong>
        <span class="admin-kpi-note">已创建的券模板</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">发放中</span>
        <strong class="admin-kpi-value">{{ couponStats.issuing }}<small>种</small></strong>
        <span class="admin-kpi-note">用户端可以领取</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">累计发放</span>
        <strong class="admin-kpi-value">{{ couponStats.issued }}<small>张</small></strong>
        <span class="admin-kpi-note">全部券模板已发放量</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">剩余额度</span>
        <strong class="admin-kpi-value">{{ couponStats.remaining }}<small>张</small></strong>
        <span class="admin-kpi-note">全部券模板剩余可发量</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">COUPON CONTROL</span>
          <h3>券模板</h3>
        </div>
        <span>共 {{ coupons.length }} 种</span>
      </div>
      <el-table :data="coupons" empty-text="还没有优惠券">
        <el-table-column prop="name" label="名称" min-width="150" />
        <el-table-column label="规则" min-width="220">
          <template #default="{ row }">
            <span>{{ couponText(row) }}</span>
            <span v-if="!isSupportedType(row.discountType)" class="legacy-note">历史类型</span>
          </template>
        </el-table-column>
        <el-table-column label="发放 / 总量" width="190">
          <template #default="{ row }">
            <div class="issue-copy">{{ row.issueNum }} / {{ row.totalNum }}</div>
            <el-progress :percentage="issuePercent(row)" :stroke-width="5" color="var(--color-accent)" :show-text="false" />
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="330">
          <template #default="{ row }">
            <div class="action-group">
              <el-button text type="primary" @click="preheat(row)">预热</el-button>
              <el-button v-if="row.status !== 2" text type="success" @click="issue(row)">启用发放</el-button>
              <el-button v-if="row.status === 2" text type="warning" @click="reheat(row)">校准</el-button>
              <el-button v-if="row.status === 2" text type="danger" @click="pause(row)">暂停</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="dialogVisible" title="新增优惠券" width="560px">
      <el-form :model="form" label-width="110px">
        <el-form-item label="名称">
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="优惠类型">
          <el-select v-model="form.discountType" style="width: 100%">
            <el-option label="无门槛" :value="1" />
            <el-option label="折扣" :value="2" />
          </el-select>
        </el-form-item>
        <el-form-item :label="form.discountType === 2 ? '折扣(80=8折)' : '优惠金额(元)'">
          <el-input-number v-model="form.discountValue" :min="1" :max="form.discountType === 2 ? 99 : undefined" style="width: 100%" />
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
import {
  ElButton, ElDatePicker, ElDialog, ElForm, ElFormItem, ElInput,
  ElInputNumber, ElMessage, ElOption, ElProgress, ElSelect, ElTable,
  ElTableColumn, ElTag
} from 'element-plus'
// 优惠券管理组件职责：创建优惠券并控制发放状态（开始发放 / 暂停）。
// 关键状态：coupons（券列表）、form（创建表单：优惠类型、优惠值、总量、限领、有效天数、发放时段）、
// dialogVisible/saving（弹窗与提交状态）。
import { computed, onMounted, reactive, ref } from 'vue'
import { getAdminCoupons, issueCoupon, pauseCoupon, preheatCoupon, reheatCoupon, saveCoupon } from '../api'

const coupons = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const couponStats = computed(() => ({
  issuing: coupons.value.filter((coupon) => coupon.status === 2).length,
  issued: coupons.value.reduce((sum, coupon) => sum + (coupon.issueNum || 0), 0),
  remaining: coupons.value.reduce((sum, coupon) => sum + Math.max((coupon.totalNum || 0) - (coupon.issueNum || 0), 0), 0)
}))
const form = reactive({
  name: '',
  discountType: 1,
  discountValue: 10,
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

// 优惠券规则文案：discountType 1 无门槛、2 折扣
function couponText(c) {
  if (c.discountType === 1) return `无门槛减 ¥${yuan(c.discountValue)}`
  if (c.discountType === 2) return `${c.discountValue / 10} 折`
  return '历史优惠券，规则以券名为准'
}

function isSupportedType(type) {
  return type === 1 || type === 2
}

function issuePercent(coupon) {
  if (!coupon.totalNum) return 0
  return Math.min(100, Math.round(((coupon.issueNum || 0) / coupon.totalNum) * 100))
}

// 券状态文案映射：1 待发放、2 已启用、3 暂停、4 已结束
function statusText(value) {
  return { 1: '待发放', 2: '已启用', 3: '暂停', 4: '已结束' }[value] || '-'
}

// 券状态标签颜色：已启用绿色、暂停红色、待发放橙色，其余灰色
function statusType(value) {
  return { 2: 'success', 3: 'danger', 1: 'warning' }[value] || 'info'
}

// 重置创建表单为默认值
function reset() {
  form.name = ''
  form.discountType = 1
  form.discountValue = 10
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
// 无门槛券（discountType = 1）由元换算为分；创建后状态置为 2（已启用），时间留空提交 null
async function submit() {
  saving.value = true
  try {
    const isRate = form.discountType === 2
    await saveCoupon({
      name: form.name,
      discountType: form.discountType,
      discountValue: isRate ? form.discountValue : Math.round(form.discountValue * 100),
      totalNum: form.totalNum,
      userLimit: form.userLimit,
      termDays: form.termDays,
      issueBeginTime: form.issueBeginTime || null,
      issueEndTime: form.issueEndTime || null,
      status: 2
    })
    ElMessage.success('创建成功')
    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

// 独立预热：把数据加载进 Redis，不改变数据库状态
async function preheat(row) {
  await preheatCoupon(row.id)
  ElMessage.success('已预热到 Redis')
}

// 启用发放：把券置为已启用（是否可领由发放时间窗决定）
async function issue(row) {
  await issueCoupon(row.id)
  ElMessage.success('已启用发放')
  await load()
}

// 校准预热：按数据库真实余量与已领记录重建 Redis 缓存
async function reheat(row) {
  await reheatCoupon(row.id)
  ElMessage.success('已完成 Redis 校准')
}

// 暂停发放：停止用户领取，已领取的券不受影响
async function pause(row) {
  await pauseCoupon(row.id)
  ElMessage.success('已暂停')
  await load()
}

onMounted(load)
</script>

<style scoped>
.issue-copy {
  margin-bottom: 6px;
  font-family: var(--font-display);
  font-variant-numeric: tabular-nums;
  font-size: 13px;
}
</style>
