<!--
  页面：我的订单（Orders）。
  路由：/orders（需要登录，见 router.js）。
  依赖接口：getOrders（分页，可按状态过滤）、payOrder（模拟支付）、cancelOrder（取消并退回库存与优惠券）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">我的订单</h2>
        <div style="color: #64748b">模拟支付订单，不会产生真实扣款</div>
      </div>
      <div class="status-tabs" role="tablist" aria-label="订单状态筛选">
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
    </div>

    <div class="summary-grid">
      <article class="summary-card is-dark">
        <span class="summary-label">当前结果</span>
        <strong class="summary-value">{{ orders.length }}<small>单</small></strong>
        <span class="summary-note">本页订单数量</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">待支付</span>
        <strong class="summary-value">{{ orderStats.pending }}<small>单</small></strong>
        <span class="summary-note">可继续模拟支付</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">已支付</span>
        <strong class="summary-value">{{ orderStats.paid }}<small>单</small></strong>
        <span class="summary-note">本页已完成支付</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">已取消</span>
        <strong class="summary-value">{{ orderStats.cancelled }}<small>单</small></strong>
        <span class="summary-note">库存与优惠券已退回</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">ORDER LEDGER</span>
          <h3>订单明细</h3>
        </div>
        <span>共 {{ page.total }} 单</span>
      </div>
      <el-table :data="orders" empty-text="还没有订单">
        <el-table-column prop="orderNo" label="订单号" min-width="220">
          <template #default="{ row }">
            <span class="order-no">{{ row.orderNo }}</span>
            <span v-if="row.seckillId" class="legacy-note">秒杀</span>
          </template>
        </el-table-column>
        <el-table-column label="商品" min-width="220">
          <template #default="{ row }">
            <div v-for="item in row.items" :key="item.productId">
              {{ item.productName }} × {{ item.quantity }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="金额" width="150">
          <template #default="{ row }">
            <div class="money">¥{{ yuan(row.payAmount) }}</div>
            <div class="order-discount">优惠 ¥{{ yuan(row.discountAmount) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="创建时间" min-width="170" />
        <el-table-column label="操作" width="180">
          <template #default="{ row }">
            <div v-if="row.status === 0" class="action-group">
              <el-button text type="success" @click="pay(row)">模拟支付</el-button>
              <el-button text type="danger" @click="cancel(row)">取消</el-button>
            </div>
            <span v-else class="order-placeholder">—</span>
          </template>
        </el-table-column>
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
import { ElButton, ElMessage, ElPagination, ElTable, ElTableColumn, ElTag } from 'element-plus'
// 我的订单页组件职责：按状态分页展示订单，对待支付订单提供模拟支付与取消。
// 关键状态：orders（当前页订单）、status（状态过滤：0 待支付、1 已支付、2 已取消、3 已完成）、page（分页参数）。
import { computed, onMounted, reactive, ref } from 'vue'
import { cancelOrder, getOrders, payOrder } from '../api'

const orders = ref([])
const status = ref(null)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })
const statusOptions = [
  { label: '全部', value: null },
  { label: '待支付', value: 0 },
  { label: '已支付', value: 1 },
  { label: '已取消', value: 2 },
  { label: '已完成', value: 3 }
]
const orderStats = computed(() => ({
  pending: orders.value.filter((row) => row.status === 0).length,
  paid: orders.value.filter((row) => row.status === 1 || row.status === 3).length,
  cancelled: orders.value.filter((row) => row.status === 2).length
}))

function selectStatus(value) {
  if (status.value === value) return
  status.value = value
  page.pageNo = 1
  load()
}

// 金额格式化：后端以分为单位存储，展示时换算为元并保留两位小数
function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

// 订单状态文案映射
function statusText(value) {
  return { 0: '待支付', 1: '已支付', 2: '已取消', 3: '已完成' }[value] || '-'
}

// 订单状态标签颜色：待支付橙色、已支付绿色、已取消/已完成灰色
function statusType(value) {
  return { 0: 'warning', 1: 'success', 2: 'info', 3: '' }[value] || 'info'
}

// 分页加载订单；status 为 null 时不传，表示全部状态
async function load() {
  const data = await getOrders({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    status: status.value ?? undefined
  })
  orders.value = data?.list || []
  page.total = data?.total || 0
}

// 模拟支付：仅待支付订单可操作，成功后刷新列表
async function pay(row) {
  await payOrder(row.id)
  ElMessage.success('模拟支付成功')
  await load()
}

// 取消订单：后端会回退库存与已占用的优惠券，成功后刷新列表
async function cancel(row) {
  await cancelOrder(row.id)
  ElMessage.success('订单已取消，库存和优惠券已退回')
  await load()
}

onMounted(load)
</script>

<style scoped>
.order-no {
  color: var(--color-primary-deep);
  font-family: var(--font-display);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.01em;
}
.order-discount,
.order-placeholder {
  color: var(--color-muted);
  font-size: 11px;
}
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
</style>
