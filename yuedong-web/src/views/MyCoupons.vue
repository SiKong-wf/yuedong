<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">我的优惠券</h2>
        <div style="color: #64748b">下单时选择可用优惠券</div>
      </div>
      <div>
        <el-select v-model="status" clearable placeholder="全部状态" style="width: 150px" @change="load">
          <el-option label="未使用" :value="1" />
          <el-option label="已使用" :value="2" />
          <el-option label="已过期" :value="3" />
        </el-select>
        <el-button type="success" @click="$router.push('/mall')">去领券</el-button>
      </div>
    </div>

    <div class="page-card">
      <el-empty v-if="!coupons.length" description="还没有优惠券" />
      <div v-else class="coupon-list">
        <div v-for="c in coupons" :key="c.id" class="coupon-card" :class="{ disabled: c.status !== 1 }">
          <div class="coupon-main">
            <div class="coupon-name">{{ c.name }}</div>
            <div class="coupon-rule">
              {{ c.discountType === 4 ? `满${yuan(c.thresholdAmount)}减${yuan(c.discountValue)}` : c.discountType === 3 ? `无门槛减${yuan(c.discountValue)}` : c.discountType === 2 ? `${c.discountValue / 10}折` : '优惠券' }}
            </div>
            <div class="coupon-term">有效期至 {{ c.termEndTime }}</div>
          </div>
          <div class="coupon-status">
            <el-tag :type="statusType(c.status)" size="small">{{ statusText(c.status) }}</el-tag>
          </div>
        </div>
      </div>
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
import { getMyCoupons } from '../api'

const coupons = ref([])
const status = ref(null)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

function statusText(value) {
  return { 1: '未使用', 2: '已使用', 3: '已过期' }[value] || '-'
}

function statusType(value) {
  return { 1: 'success', 2: 'info', 3: 'danger' }[value] || 'info'
}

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
.coupon-list {
  display: grid;
  gap: 14px;
}

.coupon-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border: 1px solid #e2e8f0;
  border-left: 5px solid #22c55e;
  border-radius: 12px;
  padding: 16px;
}

.coupon-card.disabled {
  opacity: 0.55;
  border-left-color: #94a3b8;
}

.coupon-name {
  font-weight: 800;
  font-size: 17px;
}

.coupon-rule {
  color: #d97706;
  font-weight: 700;
  margin: 4px 0;
}

.coupon-term {
  color: #94a3b8;
  font-size: 12px;
}
</style>
