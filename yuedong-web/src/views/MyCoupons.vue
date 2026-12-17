<!--
  页面：我的优惠券（MyCoupons）。
  路由：/coupons（需要登录，见 router.js）。
  依赖接口：getMyCoupons（分页，可按状态过滤）；领取优惠券入口在 /mall 页面。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">我的优惠券</h2>
        <div style="color: #64748b">下单时选择可用优惠券</div>
      </div>
      <div class="coupon-actions">
        <div class="status-tabs" role="tablist" aria-label="优惠券状态筛选">
          <button
            v-for="option in statusOptions"
            :key="option.label"
            type="button"
            role="tab"
            :aria-selected="status === option.value"
            :class="['status-tab', { active: status === option.value }]"
            @click="selectStatus(option.value)"
          >
            {{ option.label }}
          </button>
        </div>
        <el-button type="success" @click="$router.push('/mall')">去领券</el-button>
      </div>
    </div>

    <div class="summary-grid three">
      <article class="summary-card is-dark">
        <span class="summary-label">当前结果</span>
        <strong class="summary-value">{{ coupons.length }}<small>张</small></strong>
        <span class="summary-note">本页优惠券数量</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">可使用</span>
        <strong class="summary-value">{{ couponStats.unused }}<small>张</small></strong>
        <span class="summary-note">下单时可直接选择</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">不可使用 / 已失效</span>
        <strong class="summary-value">{{ couponStats.inactive }}<small>张</small></strong>
        <span class="summary-note">含历史类型与已失效券</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">MY COUPONS</span>
          <h3>优惠券夹</h3>
        </div>
        <span>共 {{ page.total }} 张</span>
      </div>
      <el-empty v-if="!coupons.length" description="还没有优惠券" />
      <div v-else class="coupon-list">
        <div v-for="c in coupons" :key="c.id" class="coupon-card" :class="{ disabled: c.status !== 1 }">
          <div class="coupon-main">
            <div class="coupon-name">{{ c.name }}</div>
            <div class="coupon-rule">{{ couponValue(c) }}</div>
            <div class="coupon-description">
              {{ couponDescription(c) }}
              <span v-if="!isSupportedCoupon(c)" class="legacy-note">历史类型</span>
            </div>
            <div class="coupon-term">有效期至 {{ c.termEndTime }}</div>
          </div>
          <div class="coupon-status">
            <el-tag :type="isSupportedCoupon(c) ? statusType(c.status) : 'info'" size="small">
              {{ isSupportedCoupon(c) ? statusText(c.status) : '历史券' }}
            </el-tag>
          </div>
        </div>
      </div>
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
import { ElButton, ElEmpty, ElPagination, ElTag } from 'element-plus'
// 我的优惠券页组件职责：分页展示已领取的优惠券，并按状态过滤。
// 关键状态：coupons（当前页优惠券）、status（1 未使用、2 已使用、3 已过期）、page（分页参数）。
import { computed, onMounted, reactive, ref } from 'vue'
import { getMyCoupons } from '../api'

const coupons = ref([])
const status = ref(null)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })
const statusOptions = [
  { label: '全部', value: null },
  { label: '未使用', value: 1 },
  { label: '已使用', value: 2 },
  { label: '已过期', value: 3 }
]
const couponStats = computed(() => ({
  unused: coupons.value.filter((coupon) => coupon.status === 1 && isSupportedCoupon(coupon)).length,
  inactive: coupons.value.filter((coupon) => coupon.status !== 1 || !isSupportedCoupon(coupon)).length
}))

function selectStatus(value) {
  if (status.value === value) return
  status.value = value
  page.pageNo = 1
  load()
}

function isSupportedCoupon(coupon) {
  return coupon.discountType === 1 || coupon.discountType === 2
}

function couponValue(coupon) {
  if (coupon.discountType === 1) return `¥${yuan(coupon.discountValue)}`
  if (coupon.discountType === 2) return `${coupon.discountValue / 10} 折`
  return '历史券'
}

function couponDescription(coupon) {
  if (coupon.discountType === 1) return '无门槛立减'
  if (coupon.discountType === 2) return '订单享折扣'
  return '规则以券名为准'
}

// 金额格式化：后端金额单位为分，展示为元
function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

// 用户券状态文案映射
function statusText(value) {
  return { 1: '未使用', 2: '已使用', 3: '已过期' }[value] || '-'
}

// 用户券状态标签颜色：未使用绿色、已使用灰色、已过期红色
function statusType(value) {
  return { 1: 'success', 2: 'info', 3: 'danger' }[value] || 'info'
}

// 分页加载我的优惠券；status 为 null 时不传，表示全部状态
async function load() {
  const data = await getMyCoupons({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    status: status.value ?? undefined
  })
  coupons.value = data?.list || []
  page.total = data?.total || 0
}

onMounted(load)
</script>

<style scoped>
.coupon-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.coupon-description {
  color: var(--color-muted);
  font-size: 12px;
}
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
.coupon-list {
  display: grid;
  gap: 12px;
}
.coupon-card {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 20px 22px 20px 26px;
  overflow: hidden;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-left: 5px solid var(--color-accent);
  border-radius: var(--radius-sm);
}
.coupon-card::after {
  content: "YUE";
  position: absolute;
  right: 92px;
  color: rgba(23, 60, 48, 0.045);
  font-family: var(--font-display);
  font-size: 54px;
  font-weight: 800;
  pointer-events: none;
}
.coupon-card.disabled {
  opacity: 0.58;
  border-left-color: var(--color-border-strong);
}
.coupon-name {
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 17px;
  font-weight: 600;
}
.coupon-rule {
  margin: 6px 0 2px;
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 700;
  letter-spacing: -0.03em;
}
.coupon-term {
  color: var(--color-muted);
  font-size: 12px;
}
.coupon-status {
  position: relative;
  z-index: 1;
  flex: none;
}
@media (max-width: 520px) {
  .coupon-actions {
    align-items: stretch;
    flex-direction: column;
  }
  .coupon-card {
    padding: 16px;
  }
  .coupon-card::after {
    display: none;
  }
}
</style>
