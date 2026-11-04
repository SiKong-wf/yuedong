<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">运动商城</h2>
        <div style="color: #64748b">用优惠券购买运动装备，订单支持模拟支付</div>
      </div>
      <el-select v-model="categoryId" clearable placeholder="全部分类" style="width: 160px" @change="loadProducts">
        <el-option v-for="c in categories" :key="c.id" :label="c.name" :value="c.id" />
      </el-select>
    </div>

    <div class="page-card" style="margin-bottom: 18px">
      <div class="toolbar">
        <h3 style="margin: 0">可领取优惠券</h3>
        <el-button text type="success" @click="$router.push('/coupons')">我的优惠券</el-button>
      </div>
      <el-empty v-if="!coupons.length" description="暂无发放中的优惠券" :image-size="70" />
      <div v-else class="coupon-grid">
        <div v-for="c in coupons" :key="c.id" class="coupon-card">
          <div class="coupon-name">{{ c.name }}</div>
          <div class="coupon-rule">{{ couponText(c) }}</div>
          <div class="coupon-term">有效期至 {{ c.issueEndTime || '长期' }}</div>
          <el-button size="small" type="warning" :disabled="c.received || !c.available" @click="receive(c)">
            {{ c.received ? '已领取' : c.available ? '领取' : '已领完' }}
          </el-button>
        </div>
      </div>
    </div>

    <div class="product-grid" v-loading="loading">
      <div v-for="p in products" :key="p.id" class="product-card">
        <div class="product-cover">
          <el-image v-if="p.coverUrl" :src="p.coverUrl" fit="cover" class="cover-img">
            <template #error><div class="cover-placeholder">运动装备</div></template>
          </el-image>
          <div v-else class="cover-placeholder">运动装备</div>
        </div>
        <div class="product-body">
          <div class="product-name">{{ p.name }}</div>
          <div class="product-sub">{{ p.subtitle }}</div>
          <div class="product-price">¥{{ yuan(p.price) }}</div>
          <div class="product-stock">库存 {{ p.stock }} · 已售 {{ p.sold }}</div>
          <el-button type="success" style="width: 100%" :disabled="p.stock <= 0" @click="openBuy(p)">
            {{ p.stock > 0 ? '立即购买' : '已售罄' }}
          </el-button>
        </div>
      </div>
      <el-empty v-if="!loading && !products.length" description="暂无商品" />
    </div>

    <div style="display: flex; justify-content: flex-end; margin-top: 16px">
      <el-pagination
        v-model:current-page="page.pageNo"
        v-model:page-size="page.pageSize"
        layout="total, prev, pager, next"
        :total="page.total"
        @current-change="loadProducts"
      />
    </div>

    <el-dialog v-model="buyVisible" title="确认购买" width="500px">
      <div v-if="selected" class="buy-product">
        <div class="buy-name">{{ selected.name }}</div>
        <div class="buy-price">¥{{ yuan(selected.price) }} × {{ buyForm.quantity }}</div>
      </div>
      <el-form label-width="90px" style="margin-top: 16px">
        <el-form-item label="购买数量">
          <el-input-number v-model="buyForm.quantity" :min="1" :max="selected?.stock || 1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="优惠券">
          <el-select v-model="buyForm.userCouponId" clearable placeholder="不使用优惠券" style="width: 100%">
            <el-option
              v-for="uc in myCoupons"
              :key="uc.id"
              :label="uc.name + '（' + couponText(uc) + '）'"
              :value="uc.id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="buy-total">
        预计支付：<span>¥{{ yuan(estimatedPay) }}</span>
      </div>
      <template #footer>
        <el-button @click="buyVisible = false">取消</el-button>
        <el-button type="success" :loading="submitting" @click="submitOrder">创建订单</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createOrder,
  getAvailableCoupons,
  getMyCoupons,
  getProductCategories,
  getProducts,
  payOrder,
  receiveCoupon
} from '../api'

const categories = ref([])
const products = ref([])
const coupons = ref([])
const myCoupons = ref([])
const categoryId = ref(null)
const loading = ref(false)
const submitting = ref(false)
const buyVisible = ref(false)
const selected = ref(null)
const page = reactive({ pageNo: 1, pageSize: 8, total: 0 })
const buyForm = reactive({ quantity: 1, userCouponId: null, requestId: '' })

const selectedCoupon = computed(() =>
  myCoupons.value.find((c) => c.id === buyForm.userCouponId)
)

const estimatedPay = computed(() => {
  if (!selected.value) return 0
  const total = selected.value.price * buyForm.quantity
  const c = selectedCoupon.value
  if (!c) return total
  const threshold = c.thresholdAmount || 0
  if (total < threshold) return total
  let discount = 0
  if (c.discountType === 3) discount = c.discountValue || 0
  if (c.discountType === 4) discount = c.discountValue || 0
  if (c.discountType === 2) discount = Math.floor((total * (100 - (c.discountValue || 0))) / 100)
  if (c.discountType === 1) discount = Math.floor(total / Math.max(threshold, 1)) * (c.discountValue || 0)
  if (c.maxDiscountAmount > 0) discount = Math.min(discount, c.maxDiscountAmount)
  return Math.max(total - Math.min(discount, total), 0)
})

function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

function couponText(c) {
  const value = yuan(c.discountValue)
  if (c.discountType === 4) return `满${yuan(c.thresholdAmount)}减${value}`
  if (c.discountType === 3) return `无门槛减${value}`
  if (c.discountType === 2) return `${c.discountValue / 10}折`
  if (c.discountType === 1) return `每满${yuan(c.thresholdAmount)}减${value}`
  return c.name
}

async function loadProducts() {
  loading.value = true
  try {
    const data = await getProducts({
      pageNo: page.pageNo,
      pageSize: page.pageSize,
      categoryId: categoryId.value || undefined
    })
    products.value = data?.list || []
    page.total = data?.total || 0
  } finally {
    loading.value = false
  }
}

async function loadCoupons() {
  try {
    coupons.value = await getAvailableCoupons()
  } catch (e) {
    coupons.value = []
  }
}

async function receive(c) {
  await receiveCoupon(c.id)
  ElMessage.success('领取成功')
  await loadCoupons()
}

async function openBuy(p) {
  selected.value = p
  buyForm.quantity = 1
  buyForm.userCouponId = null
  buyForm.requestId = crypto.randomUUID()
  const data = await getMyCoupons({ pageNo: 1, pageSize: 100, status: 1 })
  myCoupons.value = data?.list || []
  buyVisible.value = true
}

async function submitOrder() {
  submitting.value = true
  try {
    const order = await createOrder({
      productId: selected.value.id,
      quantity: buyForm.quantity,
      userCouponId: buyForm.userCouponId || null,
      requestId: buyForm.requestId
    })
    buyVisible.value = false
    try {
      await ElMessageBox.confirm(
        `订单已创建，需支付 ¥${yuan(order.payAmount)}，是否模拟支付？`,
        '模拟支付',
        { type: 'success', confirmButtonText: '立即支付', cancelButtonText: '稍后支付' }
      )
      await payOrder(order.id)
      ElMessage.success('模拟支付成功')
    } catch (e) {
      ElMessage.info('订单已创建，可在我的订单中支付')
    }
    await loadProducts()
    await loadCoupons()
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  categories.value = await getProductCategories()
  await Promise.all([loadProducts(), loadCoupons()])
})
</script>

<style scoped>
.coupon-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 14px;
}

.coupon-card {
  border: 1px dashed #f59e0b;
  background: #fffbeb;
  border-radius: 12px;
  padding: 14px;
}

.coupon-name {
  font-weight: 800;
  margin-bottom: 6px;
}

.coupon-rule {
  color: #d97706;
  font-weight: 700;
  margin-bottom: 4px;
}

.coupon-term {
  color: #94a3b8;
  font-size: 12px;
  margin-bottom: 10px;
}

.product-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 18px;
}

.product-card {
  background: #fff;
  border-radius: 16px;
  overflow: hidden;
  box-shadow: 0 4px 18px rgba(15, 23, 42, 0.06);
}

.product-cover {
  height: 160px;
  background: linear-gradient(135deg, #dcfce7, #ffedd5);
}

.cover-img {
  width: 100%;
  height: 100%;
}

.cover-placeholder {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #16a34a;
  font-weight: 700;
}

.product-body {
  padding: 14px;
}

.product-name {
  font-weight: 800;
  font-size: 16px;
}

.product-sub {
  color: #64748b;
  font-size: 12px;
  margin: 4px 0 10px;
}

.product-price {
  color: #dc2626;
  font-size: 22px;
  font-weight: 800;
  margin-bottom: 4px;
}

.product-stock {
  color: #94a3b8;
  font-size: 12px;
  margin-bottom: 12px;
}

.buy-name {
  font-weight: 800;
  font-size: 18px;
}

.buy-price {
  color: #dc2626;
  margin-top: 6px;
}

.buy-total {
  text-align: right;
  margin-top: 12px;
  color: #64748b;
}

.buy-total span {
  color: #dc2626;
  font-size: 22px;
  font-weight: 800;
}
</style>
