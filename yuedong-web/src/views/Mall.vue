<!--
  页面：运动商城（Mall）。
  路由：/mall（需要登录，见 router.js）。
  依赖接口：getProductCategories（分类）、getProducts（商品分页+分类过滤）、
  getAvailableCoupons（可领取券）、receiveCoupon（异步领券）、getCouponReceipt（轮询领券回执）、
  getSeckillList（秒杀列表）、submitSeckillOrder（秒杀抢购）、getSeckillOrderResult（轮询秒杀排队结果）、
  getMyCoupons（购买时选择可用券）、createOrder（下单）、payOrder（模拟支付）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">运动商城</h2>
        <p class="page-subtitle">为下一次出发，挑一件真正用得上的装备。</p>
      </div>
    </div>

    <section v-if="!coupons.length" class="coupon-desk is-empty">
      <div class="coupon-desk-mark" aria-hidden="true">
        <svg viewBox="0 0 48 48" fill="none">
          <path d="M8 15.5h32v6a3.5 3.5 0 0 0 0 7v6H8v-6a3.5 3.5 0 0 0 0-7v-6Z" />
          <path d="M18 15.5v19" />
        </svg>
      </div>
      <div class="coupon-desk-copy">
        <span class="section-kicker">COUPON DESK</span>
        <strong>本期没有可领取的优惠券</strong>
        <p>已经领取的优惠券仍可在下单时使用。</p>
      </div>
      <button type="button" @click="$router.push('/coupons')">查看我的优惠券 <span>→</span></button>
    </section>
    <section v-else class="coupon-desk">
      <header class="coupon-desk-head">
        <div>
          <span class="section-kicker">COUPON DESK</span>
          <h3>可领取优惠券</h3>
        </div>
        <button type="button" @click="$router.push('/coupons')">我的优惠券 <span>→</span></button>
      </header>
      <div class="coupon-grid">
        <article
          v-for="c in coupons"
          :key="c.id"
          class="coupon-ticket"
          @pointermove="handleTicketPointer"
          @pointerleave="resetTicketPointer"
        >
          <span class="coupon-sheen" aria-hidden="true"></span>
          <div class="coupon-stub">
            <span>优惠</span>
            <strong>{{ couponValue(c) }}</strong>
          </div>
          <div class="coupon-info">
            <h4>{{ c.name }}</h4>
            <p>{{ couponText(c) }}</p>
            <small>有效期至 {{ c.issueEndTime || '长期' }}</small>
          </div>
          <el-button type="primary" :disabled="!c.canReceive || receiving.has(c.id)" @click="receive(c)">
            {{ couponBtnText(c) }}
          </el-button>
        </article>
      </div>
    </section>

    <div v-if="seckillList.length" class="page-card seckill-section">
      <div class="toolbar">
        <div>
          <span class="section-kicker">LIMITED RELEASE</span>
          <h3>限时秒杀</h3>
        </div>
        <div class="seckill-head-actions">
          <span class="seckill-tech">Redis 预扣 · MQ 异步削峰 · 不叠加优惠券</span>
          <el-button class="seckill-refresh" text @click="loadSeckill">刷新余量</el-button>
        </div>
      </div>
      <div class="seckill-grid" :class="{ 'is-single': seckillList.length === 1 }">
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
            color="var(--color-accent)"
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
              type="success"
              style="flex: 1"
              :disabled="!canGrab(s)"
              :loading="grabbingId === s.id"
              @click="grabSeckill(s)"
            >
              {{ grabBtnText(s) }}
              <i class="action-arrow" aria-hidden="true">↗</i>
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <div class="product-section-head">
      <div>
        <span class="section-kicker">GEAR EDIT</span>
        <h3>精选装备</h3>
      </div>
      <div class="category-tabs" role="tablist" aria-label="商品分类">
        <button
          type="button"
          role="tab"
          :aria-selected="categoryId === null"
          :class="['category-tab', { active: categoryId === null }]"
          @click="selectCategory(null)"
        >
          全部
        </button>
        <button
          v-for="category in categories"
          :key="category.id"
          type="button"
          role="tab"
          :aria-selected="categoryId === category.id"
          :class="['category-tab', { active: categoryId === category.id }]"
          @click="selectCategory(category.id)"
        >
          {{ category.name }}
        </button>
      </div>
      <span class="product-count">共 {{ page.total }} 件</span>
    </div>

    <div
      class="product-grid"
      :class="{ 'is-single': products.length === 1, 'is-pair': products.length === 2 }"
      v-loading="loading"
    >
      <article
        v-for="(p, index) in products"
        :key="p.id"
        :class="['product-card', productClass(index)]"
        @pointermove="handleProductTilt"
        @pointerleave="resetProductTilt"
      >
        <div class="product-cover">
          <el-image v-if="p.coverUrl" :src="p.coverUrl" fit="cover" class="cover-img">
            <template #error><div class="cover-placeholder">运动装备</div></template>
          </el-image>
          <div v-else class="cover-placeholder">运动装备</div>
          <span class="product-index">{{ String(index + 1).padStart(2, '0') }}</span>
          <span class="product-category">{{ p.categoryName || '精选装备' }}</span>
          <span v-if="index === 0" class="product-badge">EDITOR'S PICK</span>
        </div>
        <div class="product-body">
          <div class="product-meta">
            <span>{{ p.categoryName || '精选装备' }}</span>
            <span>库存 {{ p.stock }}</span>
          </div>
          <h4 class="product-name">{{ p.name }}</h4>
          <div class="product-price-row">
            <strong class="product-price">¥{{ yuan(p.price) }}</strong>
            <span>已售 {{ p.sold }}</span>
          </div>
          <el-button
            class="product-action"
            :type="index === 0 ? 'success' : 'primary'"
            :disabled="p.stock <= 0"
            @click="openBuy(p)"
          >
            {{ p.stock > 0 ? '立即购买' : '已售罄' }}
            <i v-if="p.stock > 0" class="action-arrow" aria-hidden="true">↗</i>
          </el-button>
        </div>
      </article>
      <el-empty v-if="!loading && !products.length" description="暂无商品" />
    </div>

    <div class="product-pagination">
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
              :label="couponOptionLabel(uc)"
              :value="uc.id"
              :disabled="!isSupportedCoupon(uc)"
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
import {
  ElButton, ElDialog, ElEmpty, ElForm, ElFormItem, ElImage,
  ElInputNumber, ElMessage, ElMessageBox, ElOption, ElPagination, ElProgress,
  ElSelect, ElTag
} from 'element-plus'
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  createOrder,
  getAvailableCoupons,
  getMyCoupons,
  getProductCategories,
  getProducts,
  getSeckillList,
  getSeckillOrderResult,
  issueCouponToken,
  issueSeckillToken,
  payOrder,
  receiveCoupon,
  getCouponReceipt,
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
// 递增版本号，取消旧轮询或关闭弹窗后忽略在途响应
let pollVersion = 0
let pointerFrame = 0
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

const selectedCoupon = computed(() =>
  myCoupons.value.find((c) => c.id === buyForm.userCouponId)
)

// 预估支付金额（单位分）：discountType 1 无门槛立减，2 折率（如 80=8 折），结果不小于 0
const estimatedPay = computed(() => {
  if (!selected.value) return 0
  const total = selected.value.price * buyForm.quantity
  const c = selectedCoupon.value
  if (!c) return total
  let discount = 0
  if (c.discountType === 1) discount = c.discountValue || 0
  if (c.discountType === 2) discount = Math.floor((total * (100 - (c.discountValue || 0))) / 100)
  return Math.max(total - Math.min(discount, total), 0)
})

function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

function couponText(c) {
  if (c.discountType === 1) return `无门槛减${yuan(c.discountValue)}`
  if (c.discountType === 2) return `${c.discountValue / 10}折`
  return c.name
}

function couponValue(c) {
  if (c.discountType === 1) return `¥${yuan(c.discountValue)}`
  if (c.discountType === 2) return `${c.discountValue / 10}折`
  return '历史券'
}

function couponOptionLabel(coupon) {
  if (!isSupportedCoupon(coupon)) return `${coupon.name}（历史券，暂不可用）`
  return `${coupon.name}（${couponText(coupon)}）`
}

function isSupportedCoupon(coupon) {
  return coupon.discountType === 1 || coupon.discountType === 2
}

function couponBtnText(c) {
  if (receiving.has(c.id)) return '处理中'
  if (c.remainingLimit === 0) return '已达限额'
  if (c.issueBeginTime && nowMs.value < new Date(c.issueBeginTime).getTime()) return '未开始'
  return c.available ? '领取' : '已领完'
}

// 优惠券光斑只写两个 CSS 变量，并通过 requestAnimationFrame 合并到下一帧。
function handleTicketPointer(event) {
  if (event.pointerType === 'touch') return
  const target = event.currentTarget
  const { clientX, clientY } = event
  cancelAnimationFrame(pointerFrame)
  pointerFrame = requestAnimationFrame(() => {
    const rect = target.getBoundingClientRect()
    const x = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width))
    const y = Math.min(1, Math.max(0, (clientY - rect.top) / rect.height))
    target.style.setProperty('--pointer-x', `${x * 100}%`)
    target.style.setProperty('--pointer-y', `${y * 100}%`)
  })
}

function resetTicketPointer(event) {
  cancelAnimationFrame(pointerFrame)
  event.currentTarget.style.removeProperty('--pointer-x')
  event.currentTarget.style.removeProperty('--pointer-y')
}

// 商品卡只保留 3D 倾斜：不写入光斑、镜头或图片位移变量。
function handleProductTilt(event) {
  if (event.pointerType === 'touch') return
  const target = event.currentTarget
  const { clientX, clientY } = event
  cancelAnimationFrame(pointerFrame)
  pointerFrame = requestAnimationFrame(() => {
    const rect = target.getBoundingClientRect()
    const x = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width))
    const y = Math.min(1, Math.max(0, (clientY - rect.top) / rect.height))
    target.classList.add('is-tilting')
    target.style.setProperty('--tilt-x', `${(0.5 - y) * 4}deg`)
    target.style.setProperty('--tilt-y', `${(x - 0.5) * 5}deg`)
  })
}

function resetProductTilt(event) {
  cancelAnimationFrame(pointerFrame)
  const target = event.currentTarget
  target.classList.remove('is-tilting')
  target.style.removeProperty('--tilt-x')
  target.style.removeProperty('--tilt-y')
}

// 切换分类后回到第一页，避免沿用旧分类的分页位置
function selectCategory(id) {
  if (categoryId.value === id) return
  categoryId.value = id
  page.pageNo = 1
  loadProducts()
}

// 商品陈列角色：首件为主推，第 2、3 件为紧凑横卡，其余进入标准网格
function productClass(index) {
  if (index === 0) return 'is-featured'
  if (index <= 2) return 'is-compact'
  return 'is-standard'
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

// 加载可领取优惠券；失败时降级为空列表，不影响商品浏览
async function loadCoupons() {
  try {
    coupons.value = await getAvailableCoupons()
  } catch (e) {
    coupons.value = []
  }
}

// 异步领券：先向服务端申请带时间戳签名的防伪令牌，网络超时重试复用同一令牌；明确业务拒单时清理缓存令牌
const receiving = reactive(new Set())
const couponRequests = new Map()
async function receive(c) {
  if (receiving.has(c.id)) return
  receiving.add(c.id)
  try {
    let key = couponRequests.get(c.id)
    if (!key) {
      const tokenRes = await issueCouponToken(c.id)
      key = tokenRes.requestId
      couponRequests.set(c.id, key)
    }
    let userCouponId
    try {
      ({ userCouponId } = await receiveCoupon(c.id, key))
    } catch (e) {
      if (e?.bizCode != null) {
        couponRequests.delete(c.id)
      }
      throw e
    }
    for (let i = 0; i < 12; i++) {
      const result = await getCouponReceipt(userCouponId)
      if (result.status !== 'QUEUING') {
        couponRequests.delete(c.id)
        if (result.status === 'ISSUED') ElMessage.success('优惠券已到账')
        else ElMessage.error('领券未成功，请稍后重试')
        await loadCoupons()
        return
      }
      await new Promise(resolve => setTimeout(resolve, 500))
    }
    ElMessage.info('领券仍在处理中，请稍后查看我的优惠券')
  } finally {
    receiving.delete(c.id)
  }
}

// 每次打开弹窗生成新的下单幂等 requestId，并预取未使用（status = 1）优惠券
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
  pollVersion++
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function pollResult(orderId, attempt, version = pollVersion) {
  const current = () => version === pollVersion && seckillDialog.visible && seckillDialog.orderId === orderId
  if (!current()) return
  try {
    const res = await getSeckillOrderResult(orderId)
    if (!current()) return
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
  if (!current()) return
  if (attempt >= 15) {
    seckillDialog.state = 'TIMEOUT'
    await loadSeckill()
    return
  }
  pollTimer = setTimeout(() => pollResult(orderId, attempt + 1, version), 600)
}

const saleRequests = new Map()
async function grabSeckill(s) {
  if (grabbingId.value) return
  const version = pollVersion
  grabbingId.value = s.id
  try {
    const qty = s.perUserLimit > 1 ? (seckillQty[s.id] || 1) : 1
    const key = JSON.stringify([s.id, qty])
    let requestId = saleRequests.get(key)
    if (!requestId) {
      const tokenRes = await issueSeckillToken(s.id)
      requestId = tokenRes.requestId
      saleRequests.set(key, requestId)
    }
    let res
    try {
      res = await submitSeckillOrder(s.id, {
        quantity: qty,
        requestId
      })
    } catch (e) {
      if (e?.bizCode != null) {
        saleRequests.delete(key)
      }
      throw e
    }
    saleRequests.delete(key)
    if (version !== pollVersion) return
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
  if (!seckillDialog.order || seckillDialog.order.id !== seckillDialog.orderId) return
  const version = pollVersion
  seckillDialog.paying = true
  try {
    await payOrder(seckillDialog.order.id)
    if (version !== pollVersion) return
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

onMounted(async () => {
  clockTimer = setInterval(() => {
    nowMs.value = Date.now()
  }, 1000)
  categories.value = await getProductCategories()
  await Promise.all([loadProducts(), loadCoupons(), loadSeckill()])
})

onUnmounted(() => {
  stopPoll()
  cancelAnimationFrame(pointerFrame)
  if (clockTimer) {
    clearInterval(clockTimer)
    clockTimer = null
  }
})
</script>

<style scoped>
.section-kicker {
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.15em;
}
.page-subtitle {
  margin: 0;
  color: var(--color-muted);
  font-size: 14px;
}
.coupon-desk {
  position: relative;
  margin-bottom: 28px;
  padding: 22px 24px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
.coupon-desk.is-empty {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 22px;
}
.coupon-desk-mark {
  display: grid;
  place-items: center;
  width: 58px;
  height: 58px;
  border-right: 1px dashed var(--color-border-strong);
}
.coupon-desk-mark svg {
  width: 34px;
  height: 34px;
}
.coupon-desk-mark path {
  stroke: var(--color-primary);
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.coupon-desk-copy strong,
.coupon-desk-head h3 {
  display: block;
  margin: 5px 0 0;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.03em;
}
.coupon-desk-copy p {
  margin: 4px 0 0;
  color: var(--color-muted);
  font-size: 11px;
}
.coupon-desk button {
  min-height: 44px;
  padding: 0;
  background: transparent;
  border: 0;
  color: var(--color-primary);
  cursor: pointer;
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
}
.coupon-desk button span {
  margin-left: 8px;
  color: var(--color-muted);
  transition: transform var(--dur-fast) ease-out;
}
.coupon-desk button:hover span {
  transform: translateX(4px);
}
.coupon-desk-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}
.product-section-head {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: end;
  gap: 24px;
  margin: 8px 0 20px;
}
.product-section-head h3 {
  margin: 6px 0 0;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 25px;
  font-weight: 600;
  letter-spacing: -0.04em;
}
.product-count {
  color: var(--color-muted);
  font-size: 12px;
}
.category-tabs {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  flex-wrap: wrap;
}
.category-tab {
  min-height: 44px;
  padding: 0 16px;
  background: transparent;
  border: 1px solid var(--color-border);
  border-radius: 99px;
  color: var(--color-muted);
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  transition: background var(--dur-fast) ease-out, color var(--dur-fast) ease-out,
    border-color var(--dur-fast) ease-out;
}
.category-tab:hover {
  border-color: var(--color-primary);
  color: var(--color-primary);
}
.category-tab.active {
  background: var(--color-primary-deep);
  border-color: var(--color-primary-deep);
  color: var(--color-on-dark);
}
.seckill-section {
  position: relative;
  isolation: isolate;
  margin-bottom: 28px;
  overflow: hidden;
  background: var(--color-primary-deep);
  border: 0;
  border-radius: var(--radius-lg);
  color: var(--color-on-dark);
}
.seckill-section::before {
  content: "";
  position: absolute;
  z-index: -1;
  inset: 0;
  opacity: 0.1;
  background-image: linear-gradient(rgba(247, 244, 233, 0.2) 1px, transparent 1px),
    linear-gradient(90deg, rgba(247, 244, 233, 0.2) 1px, transparent 1px);
  background-size: 48px 48px;
  mask-image: linear-gradient(110deg, black, transparent 75%);
}
.seckill-section .toolbar {
  position: relative;
  z-index: 1;
  margin-bottom: 22px;
}
.seckill-section .toolbar h3 {
  color: var(--color-on-dark);
}
.seckill-section .section-kicker {
  color: var(--color-accent);
}
.seckill-head-actions {
  display: flex;
  align-items: center;
  gap: 16px;
}
.seckill-tech {
  padding: 5px 10px;
  border: 1px solid rgba(247, 244, 233, 0.22);
  border-radius: 4px;
  color: var(--color-on-dark-muted);
  font-size: 10px;
  letter-spacing: 0.04em;
}
.seckill-refresh {
  color: var(--color-on-dark) !important;
}
.seckill-refresh:hover {
  color: var(--color-accent) !important;
}
.seckill-grid {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 14px;
}
.seckill-grid.is-single {
  grid-template-columns: 1fr;
}
.seckill-grid.is-single .seckill-card {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(240px, 0.8fr);
  grid-template-areas: "head actions" "price actions" "meta progress";
  align-items: center;
  gap: 8px 40px;
}
.seckill-grid.is-single .seckill-head {
  grid-area: head;
  margin-bottom: 4px;
}
.seckill-grid.is-single .seckill-price-row {
  grid-area: price;
  margin-bottom: 4px;
}
.seckill-grid.is-single .seckill-meta {
  grid-area: meta;
}
.seckill-grid.is-single :deep(.el-progress) {
  grid-area: progress;
  align-self: end;
  margin: 0 !important;
}
.seckill-grid.is-single .seckill-actions {
  grid-area: actions;
  align-self: center;
}
.seckill-card {
  padding: 20px;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-top: 3px solid var(--color-accent);
  border-radius: var(--radius-sm);
}
.seckill-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}
.seckill-name {
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 16px;
  font-weight: 600;
}
.seckill-price-row {
  display: flex;
  align-items: baseline;
  gap: 9px;
  margin-bottom: 10px;
}
.seckill-price,
.product-price,
.buy-price,
.buy-total span {
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-variant-numeric: tabular-nums;
  font-weight: 700;
}
.seckill-price {
  font-size: 28px;
  letter-spacing: -0.04em;
}
.seckill-orig {
  color: var(--color-muted);
  font-size: 12px;
  text-decoration: line-through;
}
.seckill-meta {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  color: var(--color-muted);
  font-size: 11px;
}
.seckill-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
/* 秒杀卡留在深色专题区内：用同色深绿承接内容，不再出现突兀白卡。 */
.seckill-card {
  background: linear-gradient(135deg, rgba(247, 244, 233, 0.06), transparent 55%), var(--color-primary);
  border: 1px solid rgba(247, 244, 233, 0.14);
  border-top: 3px solid var(--color-accent);
  color: var(--color-on-dark);
}
.seckill-card .seckill-name {
  color: var(--color-on-dark);
}
.seckill-card .seckill-price {
  color: var(--color-accent);
}
.seckill-card .seckill-orig,
.seckill-card .seckill-meta {
  color: var(--color-on-dark-muted);
}
.seckill-card :deep(.el-tag) {
  background: rgba(247, 244, 233, 0.08);
  border-color: rgba(247, 244, 233, 0.18);
  color: var(--color-on-dark-muted);
}
.seckill-card :deep(.el-tag--danger),
.seckill-card :deep(.el-tag--warning) {
  background: rgba(255, 120, 73, 0.14);
  border-color: rgba(255, 120, 73, 0.5);
  color: var(--color-accent);
}
.seckill-card :deep(.el-progress-bar__outer) {
  background: rgba(247, 244, 233, 0.14);
}
.seckill-card :deep(.el-input-number .el-input__wrapper) {
  background: rgba(247, 244, 233, 0.08);
  border-color: rgba(247, 244, 233, 0.18);
}
.seckill-card :deep(.el-input-number__decrease),
.seckill-card :deep(.el-input-number__increase) {
  background: rgba(247, 244, 233, 0.08);
  color: var(--color-on-dark);
}
.coupon-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 12px;
}
.coupon-ticket {
  position: relative;
  display: grid;
  grid-template-columns: 112px minmax(0, 1fr) auto;
  align-items: center;
  gap: 18px;
  min-width: 0;
  padding: 16px 18px 16px 0;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}
.coupon-ticket::before,
.coupon-ticket::after {
  content: "";
  position: absolute;
  left: 112px;
  width: 12px;
  height: 12px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: 50%;
  transform: translateX(-50%);
}
.coupon-ticket::before {
  top: -7px;
}
.coupon-ticket::after {
  bottom: -7px;
}
.coupon-stub {
  align-self: stretch;
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 0 18px;
  border-right: 1px dashed var(--color-border-strong);
}
.coupon-stub span {
  color: var(--color-muted);
  font-size: 10px;
  letter-spacing: 0.08em;
}
.coupon-stub strong {
  margin-top: 4px;
  color: var(--color-primary-deep);
  font-family: var(--font-display);
  font-size: 24px;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.04em;
}
.coupon-info {
  min-width: 0;
}
.coupon-info h4 {
  margin: 0;
  overflow: hidden;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 16px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.coupon-info p {
  margin: 4px 0 2px;
  color: var(--color-muted);
  font-size: 12px;
}
.coupon-info small {
  color: var(--color-muted);
  font-size: 10px;
}
/* 商品区采用 12 列买手店网格：首件主推，2、3 件横向紧凑，其余进入标准卡片。 */
.product-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 20px;
  min-height: 180px;
}
.product-card {
  position: relative;
  min-width: 0;
  overflow: hidden;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  box-shadow: var(--shadow-1);
  transition: transform var(--dur-base) var(--ease-out), box-shadow var(--dur-base) var(--ease-out);
}
.product-card:hover {
  transform: translateY(-4px);
  box-shadow: var(--shadow-2);
}
.product-cover {
  position: relative;
  height: 240px;
  overflow: hidden;
  background: var(--color-primary-soft);
  border-bottom: 1px solid var(--color-border);
}
.cover-img {
  width: 100%;
  height: 100%;
  transition: transform var(--dur-slow) var(--ease-out);
}
.product-card:hover .cover-img {
  transform: scale(1.04);
}
.cover-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  color: var(--color-primary);
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 0.12em;
}
.product-index,
.product-category,
.product-badge {
  position: absolute;
  z-index: 2;
  top: 16px;
  min-height: 28px;
  padding: 5px 10px;
  border-radius: 4px;
  font-family: var(--font-display);
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.12em;
  line-height: 18px;
}
.product-index {
  left: 16px;
  background: rgba(14, 43, 34, 0.78);
  color: var(--color-on-dark);
}
.product-category {
  right: 16px;
  background: rgba(251, 250, 245, 0.9);
  color: var(--color-primary-deep);
}
.product-badge {
  top: 54px;
  left: 16px;
  background: var(--color-accent);
  color: var(--color-primary-deep);
}
.product-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 20px;
}
.product-meta {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  color: var(--color-muted);
  font-size: 10px;
  letter-spacing: 0.04em;
}
.product-name {
  margin: 10px 0 0;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 600;
  line-height: 1.45;
  letter-spacing: -0.03em;
}
.product-price-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin: 14px 0 18px;
}
.product-price-row > span {
  color: var(--color-muted);
  font-size: 10px;
}
.product-price {
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-size: 28px;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
  line-height: 1;
  letter-spacing: -0.04em;
}
.product-action {
  width: 100%;
  margin-top: auto;
}
.product-card.is-featured {
  grid-column: span 7;
  grid-row: span 2;
  min-height: 600px;
  border: 0;
}
.product-card.is-featured .product-cover {
  height: 100%;
  min-height: 600px;
  border: 0;
}
.product-card.is-featured .product-body {
  position: absolute;
  z-index: 2;
  right: 0;
  bottom: 0;
  left: 0;
  padding: 72px 30px 28px;
  background: linear-gradient(to bottom, transparent, rgba(14, 43, 34, 0.94) 72%);
}
.product-card.is-featured .product-meta,
.product-card.is-featured .product-price-row > span {
  color: var(--color-on-dark-muted);
}
.product-card.is-featured .product-name {
  max-width: 520px;
  color: var(--color-on-dark);
  font-size: clamp(30px, 3.2vw, 44px);
  line-height: 1.25;
}
.product-card.is-featured .product-price {
  color: var(--color-accent);
  font-size: clamp(34px, 3.4vw, 48px);
}
.product-card.is-featured .product-action {
  width: min(100%, 240px);
}
.product-card.is-compact {
  grid-column: span 5;
  display: grid;
  grid-template-columns: 42% minmax(0, 1fr);
  min-height: 290px;
}
.product-card.is-compact .product-cover {
  height: auto;
  min-height: 290px;
  border-right: 1px solid var(--color-border);
  border-bottom: 0;
}
.product-card.is-compact .product-name {
  font-size: 18px;
}
.product-card.is-standard {
  grid-column: span 4;
  display: flex;
  flex-direction: column;
}
.product-grid.is-single .product-card.is-featured {
  grid-column: 1 / -1;
  min-height: 520px;
}
.product-grid.is-single .product-card.is-featured .product-cover {
  min-height: 520px;
}
.product-grid.is-pair .product-card.is-featured {
  grid-row: auto;
  min-height: 620px;
}
.product-grid.is-pair .product-card.is-featured .product-cover {
  min-height: 620px;
}
.product-grid.is-pair .product-card.is-compact {
  display: flex;
  flex-direction: column;
}
.product-grid.is-pair .product-card.is-compact .product-cover {
  height: 330px;
  min-height: 330px;
  border-right: 0;
  border-bottom: 1px solid var(--color-border);
}
.product-grid > .el-empty {
  grid-column: 1 / -1;
}
.product-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 24px;
}
/* 高级交互层：指针位置由脚本写入 CSS 变量，这里只负责合成与反馈。 */
.coupon-ticket {
  --pointer-x: 50%;
  --pointer-y: 50%;
  isolation: isolate;
  transition: transform var(--dur-base) var(--ease-out), border-color var(--dur-fast) ease-out,
    box-shadow var(--dur-base) var(--ease-out);
}
.coupon-sheen {
  position: absolute;
  z-index: 0;
  inset: 0;
  border-radius: inherit;
  opacity: 0;
  background: radial-gradient(280px circle at var(--pointer-x) var(--pointer-y), rgba(255, 120, 73, 0.13), transparent 62%);
  pointer-events: none;
  transition: opacity var(--dur-base) ease-out;
}
.coupon-ticket > *:not(.coupon-sheen) {
  position: relative;
  z-index: 1;
}
.coupon-stub {
  transition: transform var(--dur-base) var(--ease-out);
}
.coupon-ticket:hover {
  border-color: var(--color-border-strong);
  box-shadow: var(--shadow-2);
  transform: translateY(-3px);
}
.coupon-ticket:hover .coupon-sheen {
  opacity: 1;
}
.coupon-ticket:hover .coupon-stub {
  transform: translateX(-4px);
}
.category-tab {
  position: relative;
  overflow: hidden;
  transition: background var(--dur-fast) ease-out, color var(--dur-fast) ease-out,
    border-color var(--dur-fast) ease-out, transform var(--dur-fast) ease-out,
    box-shadow var(--dur-fast) ease-out;
}
.category-tab:hover {
  transform: translateY(-1px);
}
.category-tab.active {
  box-shadow: 0 6px 16px rgba(14, 43, 34, 0.18);
  transform: translateY(-2px);
}
.seckill-card {
  transition: transform var(--dur-base) var(--ease-out), box-shadow var(--dur-base) var(--ease-out);
}
.seckill-card:hover {
  box-shadow: 0 14px 34px rgba(0, 0, 0, 0.22);
  transform: translateY(-3px);
}
.seckill-section :deep(.el-progress-bar__inner) {
  position: relative;
  overflow: hidden;
}
.seckill-section :deep(.el-progress-bar__inner)::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.55), transparent);
  transform: translateX(-100%);
  animation: progress-sheen 2.8s ease-in-out infinite;
}
.product-card {
  --tilt-x: 0deg;
  --tilt-y: 0deg;
}
.product-card.is-tilting {
  transform: perspective(1200px) rotateX(var(--tilt-x)) rotateY(var(--tilt-y)) translateY(-4px);
}
.action-arrow {
  display: inline-block;
  margin-left: 10px;
  font-style: normal;
  transition: transform var(--dur-fast) ease-out;
}
.el-button:hover .action-arrow {
  transform: translate(3px, -3px);
}
.seckill-actions .el-button:not(.is-disabled) {
  position: relative;
  overflow: hidden;
}
.seckill-actions .el-button:not(.is-disabled)::after {
  content: "";
  position: absolute;
  top: 0;
  left: -90%;
  width: 60%;
  height: 100%;
  background: linear-gradient(100deg, transparent, rgba(255, 255, 255, 0.42), transparent);
  transform: skewX(-18deg);
  animation: button-sheen 3.6s ease-in-out infinite;
}
@media (prefers-reduced-motion: no-preference) {
  .coupon-desk {
    animation: mall-enter 640ms var(--ease-out) backwards;
  }
  .seckill-section {
    animation: mall-enter 680ms var(--ease-out) 80ms backwards;
  }
  .product-section-head {
    animation: mall-enter 680ms var(--ease-out) 160ms backwards;
  }
  .product-card {
    animation: mall-enter 720ms var(--ease-out) 240ms backwards;
  }
  .product-card:nth-child(2) {
    animation-delay: 310ms;
  }
  .product-card:nth-child(3) {
    animation-delay: 380ms;
  }
  .product-card:nth-child(n + 4) {
    animation-delay: 450ms;
  }
}
@keyframes mall-enter {
  from {
    opacity: 0;
    transform: translateY(26px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
@keyframes progress-sheen {
  0%, 35% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(100%);
  }
}
@keyframes button-sheen {
  0%, 55% {
    left: -90%;
  }
  100% {
    left: 130%;
  }
}
@media (prefers-reduced-motion: reduce) {
  .coupon-desk,
  .seckill-section,
  .product-section-head,
  .product-card,
  .coupon-ticket,
  .seckill-card,
  .category-tab {
    animation: none !important;
    transition: none !important;
    transform: none !important;
  }
  .coupon-sheen,
  .seckill-section :deep(.el-progress-bar__inner)::after,
  .seckill-actions .el-button::after {
    display: none;
  }
}
.buy-name {
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 600;
}
.buy-price {
  margin-top: 6px;
  font-size: 18px;
}
.buy-total {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--color-border);
  color: var(--color-muted);
  text-align: right;
}
.buy-total span {
  font-size: 26px;
}
@media (max-width: 1100px) {
  .product-section-head {
    grid-template-columns: minmax(0, 1fr) auto;
  }
  .category-tabs {
    grid-column: 1 / -1;
    grid-row: 2;
    justify-content: flex-start;
  }
  .product-count {
    grid-column: 2;
    grid-row: 1;
  }
  .product-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .product-card.is-featured,
  .product-grid.is-single .product-card.is-featured,
  .product-grid.is-pair .product-card.is-featured {
    grid-column: 1 / -1;
    grid-row: auto;
    min-height: 520px;
  }
  .product-card.is-featured .product-cover,
  .product-grid.is-single .product-card.is-featured .product-cover,
  .product-grid.is-pair .product-card.is-featured .product-cover {
    min-height: 520px;
  }
  .product-card.is-compact,
  .product-grid.is-pair .product-card.is-compact {
    grid-column: span 1;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .product-card.is-compact .product-cover,
  .product-grid.is-pair .product-card.is-compact .product-cover {
    height: 260px;
    min-height: 260px;
    border-right: 0;
    border-bottom: 1px solid var(--color-border);
  }
  .product-card.is-standard {
    grid-column: span 1;
  }
}
@media (max-width: 640px) {
  .coupon-desk {
    padding: 18px;
  }
  .coupon-desk.is-empty {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 14px;
  }
  .coupon-desk.is-empty > button {
    grid-column: 1 / -1;
    justify-self: start;
  }
  .coupon-desk-head {
    align-items: flex-start;
    flex-direction: column;
  }
  .coupon-ticket {
    grid-template-columns: 88px minmax(0, 1fr);
    gap: 14px;
    padding-right: 14px;
  }
  .coupon-ticket::before,
  .coupon-ticket::after {
    left: 88px;
  }
  .coupon-stub {
    padding: 0 14px;
  }
  .coupon-ticket .el-button {
    grid-column: 1 / -1;
    width: 100%;
  }
  .seckill-head-actions {
    align-items: flex-start;
    flex-direction: column;
    gap: 4px;
  }
  .seckill-tech {
    display: none;
  }
  .product-section-head {
    grid-template-columns: 1fr;
    gap: 14px;
  }
  .category-tabs,
  .product-count {
    grid-column: 1;
    grid-row: auto;
  }
  .category-tabs {
    justify-content: flex-start;
  }
  .category-tab {
    padding: 0 13px;
  }
  .product-grid {
    grid-template-columns: 1fr;
    gap: 14px;
  }
  .product-card.is-featured,
  .product-grid.is-single .product-card.is-featured,
  .product-grid.is-pair .product-card.is-featured {
    grid-column: 1;
    min-height: 440px;
  }
  .product-card.is-featured .product-cover,
  .product-grid.is-single .product-card.is-featured .product-cover,
  .product-grid.is-pair .product-card.is-featured .product-cover {
    min-height: 440px;
  }
  .product-card.is-featured .product-body {
    padding: 56px 20px 20px;
  }
  .product-card.is-featured .product-name {
    font-size: 28px;
  }
  .product-card.is-featured .product-action {
    width: 100%;
  }
  .product-card.is-compact,
  .product-grid.is-pair .product-card.is-compact {
    grid-column: 1;
    display: grid;
    grid-template-columns: 40% minmax(0, 1fr);
    min-height: 220px;
  }
  .product-card.is-compact .product-cover,
  .product-grid.is-pair .product-card.is-compact .product-cover {
    height: auto;
    min-height: 220px;
    border-right: 1px solid var(--color-border);
    border-bottom: 0;
  }
  .product-card.is-compact .product-body,
  .product-card.is-standard .product-body {
    padding: 16px;
  }
  .product-card.is-compact .product-name,
  .product-card.is-standard .product-name {
    font-size: 17px;
  }
  .product-card.is-compact .product-price,
  .product-card.is-standard .product-price {
    font-size: 24px;
  }
  .product-card.is-standard {
    grid-column: 1;
  }
  .product-index,
  .product-category,
  .product-badge {
    top: 12px;
  }
  .product-index,
  .product-category {
    padding: 4px 8px;
  }
  .product-badge {
    top: 46px;
  }
  .seckill-meta {
    flex-direction: column;
  }
  .seckill-grid.is-single .seckill-card {
    display: block;
  }
  .seckill-grid.is-single .seckill-head,
  .seckill-grid.is-single .seckill-price-row,
  .seckill-grid.is-single .seckill-meta {
    margin-bottom: 10px;
  }
  .seckill-grid.is-single :deep(.el-progress) {
    margin: 6px 0 10px !important;
  }
}
</style>
