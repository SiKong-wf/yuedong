<!--
  页面：运动商城（Mall）。
  路由：/mall（需要登录，见 router.js）。
  依赖接口：getProductCategories（分类）、getProducts（商品分页+分类过滤）、getAvailableCoupons（可领取券）、
  receiveCoupon（领券）、getMyCoupons（购买时选择可用券）、createOrder（下单）、payOrder（模拟支付）。
-->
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

    <div v-if="seckillList.length" class="page-card seckill-section">
      <div class="toolbar">
        <div style="display: flex; align-items: center; gap: 10px">
          <h3 style="margin: 0; color: #dc2626">限时秒杀专区</h3>
          <el-tag type="danger" effect="dark" size="small">Redis 预扣 · MQ 异步削峰 · 不叠加优惠券</el-tag>
        </div>
        <el-button text type="danger" @click="loadSeckill">刷新余量</el-button>
      </div>
      <div class="seckill-grid">
        <div v-for="s in seckillList" :key="s.id" class="seckill-card">
          <div class="seckill-head">
            <span class="seckill-name">{{ s.productName }}</span>
            <el-tag :type="seckillStatusTag(s)" size="small">{{ seckillStatusLabel(s) }}</el-tag>
          </div>
          <div class="seckill-price-row">
            <span class="seckill-price">¥{{ yuan(s.seckillPrice) }}</span>
            <span class="seckill-orig">¥{{ yuan(s.originalPrice) }}</span>
          </div>
          <div class="seckill-meta">
            <span>剩余 {{ s.availableStock }} / {{ s.totalStock }}</span>
            <span>限购 {{ s.perUserLimit }} 件（已抢 {{ s.myBought || 0 }}）</span>
          </div>
          <el-progress
            :percentage="stockPercent(s)"
            :stroke-width="7"
            status="exception"
            :show-text="false"
            style="margin: 6px 0 10px"
          />
          <div class="seckill-actions">
            <el-input-number
              v-if="s.perUserLimit > 1"
              v-model="seckillQty[s.id]"
              :min="1"
              :max="Math.max(1, Math.min(s.availableStock || 1, s.perUserLimit - (s.myBought || 0)))"
              size="small"
              style="width: 96px"
            />
            <el-button
              type="danger"
              style="flex: 1"
              :disabled="!canGrab(s)"
              :loading="grabbingId === s.id"
              @click="grabSeckill(s)"
            >
              {{ grabBtnText(s) }}
            </el-button>
          </div>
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

    <el-dialog v-model="seckillDialog.visible" title="秒杀订单处理" width="440px" :close-on-click-modal="false" @close="stopPoll">
      <div v-if="seckillDialog.state === 'QUEUING'" style="text-align: center; padding: 18px 0">
        <div style="font-size: 16px; font-weight: 700; margin-bottom: 8px">已抢到名额，正在排队生成订单...</div>
        <div style="color: #64748b; font-size: 13px">订单号 ID：{{ seckillDialog.orderId }}</div>
      </div>
      <div v-else-if="seckillDialog.state === 'CREATED'" style="padding: 8px 0">
        <div style="font-size: 16px; font-weight: 700; color: #16a34a; margin-bottom: 10px">订单已生成，待支付</div>
        <div style="color: #475569; margin-bottom: 6px">订单号：{{ seckillDialog.order?.orderNo }}</div>
        <div style="color: #dc2626; font-size: 20px; font-weight: 800">
          应付金额：¥{{ yuan(seckillDialog.order?.payAmount) }}
        </div>
      </div>
      <div v-else-if="seckillDialog.state === 'FAILED'" style="text-align: center; padding: 14px 0">
        <div style="font-size: 16px; font-weight: 700; color: #dc2626; margin-bottom: 8px">抢购未成功</div>
        <div style="color: #64748b; font-size: 13px">{{ seckillDialog.failReason }}</div>
      </div>
      <div v-else style="text-align: center; padding: 14px 0; color: #64748b">
        下单排队时间较长，请前往「我的订单」查看生成结果。
      </div>
      <template #footer>
        <el-button @click="closeSeckillDialog">关闭</el-button>
        <el-button v-if="seckillDialog.state === 'TIMEOUT'" type="primary" @click="goOrders">前往我的订单</el-button>
        <el-button
          v-if="seckillDialog.state === 'CREATED'"
          type="success"
          :loading="seckillDialog.paying"
          @click="paySeckillOrder"
        >
          立即模拟支付
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
// 商城页组件职责：展示可领取优惠券与商品列表，支持领券、选券下单与模拟支付。
// 关键状态：categories/products（分类与商品分页）、coupons（可领取券）、myCoupons（下单可选券）、
// categoryId/page（筛选与分页）、selected + buyForm（购买弹窗：数量、所选券、幂等 requestId）。
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  createOrder,
  getAvailableCoupons,
  getMyCoupons,
  getProductCategories,
  getProducts,
  getSeckillList,
  getSeckillOrderResult,
  payOrder,
  receiveCoupon,
  submitSeckillOrder
} from '../api'

const router = useRouter()
const categories = ref([])
const products = ref([])
const seckillList = ref([])
const seckillQty = reactive({})
const grabbingId = ref(null)
const nowMs = ref(Date.now())
let clockTimer = null
let pollTimer = null
const seckillDialog = reactive({
  visible: false,
  state: 'QUEUING',
  orderId: null,
  order: null,
  failReason: '',
  paying: false
})
const coupons = ref([])
const myCoupons = ref([])
const categoryId = ref(null)
const loading = ref(false)
const submitting = ref(false)
const buyVisible = ref(false)
const selected = ref(null)
const page = reactive({ pageNo: 1, pageSize: 8, total: 0 })
const buyForm = reactive({ quantity: 1, userCouponId: null, requestId: '' })

// 当前选中的优惠券对象（按 buyForm.userCouponId 从我的券中匹配）
const selectedCoupon = computed(() =>
  myCoupons.value.find((c) => c.id === buyForm.userCouponId)
)

// 预估支付金额：先算商品总价，未达门槛不优惠；
// discountType 1 每满减、2 折扣（discountValue 为折扣力度，如 80 表示 8 折）、3 无门槛立减、4 满减；
// 若有 maxDiscountAmount 则优惠封顶，最终结果不小于 0。金额单位均为分。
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

// 金额格式化：分转元，保留两位小数
function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

// 优惠券规则文案：按 discountType 生成「满减 / 无门槛 / 折扣 / 每满减」描述
function couponText(c) {
  const value = yuan(c.discountValue)
  if (c.discountType === 4) return `满${yuan(c.thresholdAmount)}减${value}`
  if (c.discountType === 3) return `无门槛减${value}`
  if (c.discountType === 2) return `${c.discountValue / 10}折`
  if (c.discountType === 1) return `每满${yuan(c.thresholdAmount)}减${value}`
  return c.name
}

// 分页加载商品；未选分类时不传 categoryId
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

// 加载可领取优惠券；失败时降级为空列表，不影响商品浏览
async function loadCoupons() {
  try {
    coupons.value = await getAvailableCoupons()
  } catch (e) {
    coupons.value = []
  }
}

// 领取优惠券：成功后刷新可领取列表（按钮状态变为已领取/已领完）
async function receive(c) {
  await receiveCoupon(c.id)
  ElMessage.success('领取成功')
  await loadCoupons()
}

// 打开购买弹窗：记录商品、重置数量与选券，生成 requestId 作为下单幂等号，
// 并预取本人「未使用」（status = 1）的优惠券供选择
async function openBuy(p) {
  selected.value = p
  buyForm.quantity = 1
  buyForm.userCouponId = null
  buyForm.requestId = crypto.randomUUID()
  const data = await getMyCoupons({ pageNo: 1, pageSize: 100, status: 1 })
  myCoupons.value = data?.list || []
  buyVisible.value = true
}

// 提交订单：创建订单（带幂等号）后弹出模拟支付确认；
// 选择「立即支付」调用支付接口，选择「稍后支付」仅提示可去我的订单继续，最后刷新商品与券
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

async function loadSeckill() {
  try {
    const data = await getSeckillList()
    seckillList.value = data || []
    for (const s of seckillList.value) {
      if (!seckillQty[s.id]) {
        seckillQty[s.id] = 1
      }
    }
  } catch (e) {
    seckillList.value = []
  }
}

function seckillPhase(s) {
  const start = new Date(s.startTime).getTime()
  const end = new Date(s.endTime).getTime()
  if (nowMs.value < start) return 'NOT_STARTED'
  if (nowMs.value > end) return 'ENDED'
  if ((s.availableStock || 0) <= 0) return 'SOLD_OUT'
  return 'ACTIVE'
}

function seckillStatusLabel(s) {
  return {
    NOT_STARTED: '即将开始',
    ENDED: '已结束',
    SOLD_OUT: '已抢光',
    ACTIVE: '抢购中'
  }[seckillPhase(s)]
}

function seckillStatusTag(s) {
  return {
    NOT_STARTED: 'warning',
    ENDED: 'info',
    SOLD_OUT: 'info',
    ACTIVE: 'danger'
  }[seckillPhase(s)]
}

function stockPercent(s) {
  if (!s.totalStock) return 0
  return Math.min(100, Math.round(((s.availableStock || 0) / s.totalStock) * 100))
}

function canGrab(s) {
  if (seckillPhase(s) !== 'ACTIVE') return false
  return (s.myBought || 0) < (s.perUserLimit || 1)
}

function grabBtnText(s) {
  const phase = seckillPhase(s)
  if (phase === 'NOT_STARTED') return '尚未开始'
  if (phase === 'ENDED') return '已结束'
  if (phase === 'SOLD_OUT') return '已抢光'
  if ((s.myBought || 0) >= (s.perUserLimit || 1)) return '已达限购'
  return '立即抢购'
}

function stopPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function pollResult(orderId, attempt) {
  try {
    const res = await getSeckillOrderResult(orderId)
    if (res?.status === 'CREATED' && res.order) {
      seckillDialog.state = 'CREATED'
      seckillDialog.order = res.order
      await loadSeckill()
      return
    }
    if (res?.status === 'FAILED') {
      seckillDialog.state = 'FAILED'
      seckillDialog.failReason = res.failReason || '抢购失败，名额已释放'
      await loadSeckill()
      return
    }
  } catch (e) {
    // 忽略单次轮询抖动，继续下次重试
  }
  if (attempt >= 15) {
    seckillDialog.state = 'TIMEOUT'
    await loadSeckill()
    return
  }
  pollTimer = setTimeout(() => pollResult(orderId, attempt + 1), 600)
}

async function grabSeckill(s) {
  grabbingId.value = s.id
  try {
    const qty = s.perUserLimit > 1 ? (seckillQty[s.id] || 1) : 1
    const res = await submitSeckillOrder(s.id, {
      quantity: qty,
      requestId: crypto.randomUUID()
    })
    seckillDialog.orderId = res.orderId
    seckillDialog.order = null
    seckillDialog.failReason = ''
    seckillDialog.state = 'QUEUING'
    seckillDialog.visible = true
    stopPoll()
    pollResult(res.orderId, 0)
  } finally {
    grabbingId.value = null
  }
}

async function paySeckillOrder() {
  if (!seckillDialog.order) return
  seckillDialog.paying = true
  try {
    await payOrder(seckillDialog.order.id)
    ElMessage.success('模拟支付成功')
    seckillDialog.visible = false
    await loadSeckill()
  } finally {
    seckillDialog.paying = false
  }
}

function closeSeckillDialog() {
  stopPoll()
  seckillDialog.visible = false
  loadSeckill()
}

function goOrders() {
  closeSeckillDialog()
  router.push('/orders')
}

// 初始化：先取分类，再并行加载商品、可领取券与秒杀活动
onMounted(async () => {
  clockTimer = setInterval(() => {
    nowMs.value = Date.now()
  }, 1000)
  categories.value = await getProductCategories()
  await Promise.all([loadProducts(), loadCoupons(), loadSeckill()])
})

onUnmounted(() => {
  stopPoll()
  if (clockTimer) {
    clearInterval(clockTimer)
    clockTimer = null
  }
})
</script>

<style scoped>
.seckill-section {
  margin-bottom: 18px;
  border: 1px solid #fecaca;
  background: linear-gradient(135deg, #fff5f5 0%, #ffffff 100%);
}

.seckill-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 14px;
}

.seckill-card {
  background: #ffffff;
  border: 1px solid #fee2e2;
  border-radius: 12px;
  padding: 14px;
}

.seckill-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.seckill-name {
  font-weight: 800;
  font-size: 15px;
  color: #0f172a;
}

.seckill-price-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 6px;
}

.seckill-price {
  color: #dc2626;
  font-size: 22px;
  font-weight: 800;
}

.seckill-orig {
  color: #94a3b8;
  font-size: 13px;
  text-decoration: line-through;
}

.seckill-meta {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: #64748b;
}

.seckill-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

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
