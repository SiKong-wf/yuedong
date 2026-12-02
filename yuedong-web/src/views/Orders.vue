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
      <el-select v-model="status" clearable placeholder="全部状态" style="width: 150px" @change="load">
        <el-option label="待支付" :value="0" />
        <el-option label="已支付" :value="1" />
        <el-option label="已取消" :value="2" />
        <el-option label="已完成" :value="3" />
      </el-select>
    </div>

    <div class="page-card">
      <el-table :data="orders" empty-text="还没有订单">
        <el-table-column prop="orderNo" label="订单号" min-width="220">
          <template #default="{ row }">
            <span>{{ row.orderNo }}</span>
            <el-tag v-if="row.seckillId" type="danger" size="small" style="margin-left: 6px">秒杀</el-tag>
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
            <div>应付：¥{{ yuan(row.payAmount) }}</div>
            <div style="color: #94a3b8; font-size: 12px">优惠 ¥{{ yuan(row.discountAmount) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="创建时间" min-width="170" />
        <el-table-column label="操作" width="170">
          <template #default="{ row }">
            <template v-if="row.status === 0">
              <el-button text type="success" @click="pay(row)">模拟支付</el-button>
              <el-button text type="danger" @click="cancel(row)">取消</el-button>
            </template>
            <span v-else style="color: #94a3b8">-</span>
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
  </div>
</template>

<script setup>
// 我的订单页组件职责：按状态分页展示订单，对待支付订单提供模拟支付与取消。
// 关键状态：orders（当前页订单）、status（状态过滤：0 待支付、1 已支付、2 已取消、3 已完成）、page（分页参数）。
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { cancelOrder, getOrders, payOrder } from '../api'

const orders = ref([])
const status = ref(null)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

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
