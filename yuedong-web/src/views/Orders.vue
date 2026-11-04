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
        <el-table-column prop="orderNo" label="订单号" min-width="200" />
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
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { cancelOrder, getOrders, payOrder } from '../api'

const orders = ref([])
const status = ref(null)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

function statusText(value) {
  return { 0: '待支付', 1: '已支付', 2: '已取消', 3: '已完成' }[value] || '-'
}

function statusType(value) {
  return { 0: 'warning', 1: 'success', 2: 'info', 3: '' }[value] || 'info'
}

async function load() {
  const data = await getOrders({
    pageNo: page.pageNo,
    pageSize: page.pageSize,
    status: status.value ?? undefined
  })
  orders.value = data?.list || []
  page.total = data?.total || 0
}

async function pay(row) {
  await payOrder(row.id)
  ElMessage.success('模拟支付成功')
  await load()
}

async function cancel(row) {
  await cancelOrder(row.id)
  ElMessage.success('订单已取消，库存和优惠券已退回')
  await load()
}

onMounted(load)
</script>
