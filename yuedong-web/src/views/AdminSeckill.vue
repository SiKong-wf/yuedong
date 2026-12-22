<!--
  页面：秒杀管理（AdminSeckill）。
  路由：/admin/seckill（需要登录且角色为管理员，见 router.js）。
  依赖接口：getAdminSeckillList、createSeckill、publishSeckill、reheatSeckill、offlineSeckill、getAdminProducts。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">秒杀管理</h2>
        <div style="color: #64748b">配置独立秒杀库存池，发布时自动预热到 Redis</div>
      </div>
      <el-button type="success" @click="openCreate">新增秒杀活动</el-button>
    </div>

    <div class="admin-kpi-grid">
      <article class="admin-kpi is-dark">
        <span class="admin-kpi-label">全部活动</span>
        <strong class="admin-kpi-value">{{ list.length }}<small>场</small></strong>
        <span class="admin-kpi-note">已创建的秒杀活动</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">进行中</span>
        <strong class="admin-kpi-value">{{ seckillStats.active }}<small>场</small></strong>
        <span class="admin-kpi-note">Redis 库存已预热</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">剩余库存</span>
        <strong class="admin-kpi-value">{{ seckillStats.stock }}<small>件</small></strong>
        <span class="admin-kpi-note">全部活动剩余库存</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">已结束</span>
        <strong class="admin-kpi-value">{{ seckillStats.ended }}<small>场</small></strong>
        <span class="admin-kpi-note">活动库存池已关闭</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">FLASH SALE CONTROL</span>
          <h3>活动列表</h3>
        </div>
        <span>共 {{ list.length }} 场</span>
      </div>
      <el-table :data="list" empty-text="还没有秒杀活动">
        <el-table-column prop="productName" label="商品" min-width="180" />
        <el-table-column label="秒杀价 / 原价" width="170">
          <template #default="{ row }">
            <span class="money">¥{{ yuan(row.seckillPrice) }}</span>
            <span class="origin-price">¥{{ yuan(row.originalPrice) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="剩余 / 总库存" width="170">
          <template #default="{ row }">
            <div class="stock-copy">{{ row.availableStock }} / {{ row.totalStock }}</div>
            <el-progress :percentage="stockPercent(row)" :stroke-width="5" color="var(--color-accent)" :show-text="false" />
          </template>
        </el-table-column>
        <el-table-column label="限购" width="90">
          <template #default="{ row }">{{ row.perUserLimit }} 件/人</template>
        </el-table-column>
        <el-table-column label="活动时间" min-width="250">
          <template #default="{ row }">
            <div class="time-range">
              <span class="time-part"><strong>{{ formatDate(row.startTime) }}</strong><small>{{ formatClock(row.startTime) }}</small></span>
              <i>至</i>
              <span class="time-part"><strong>{{ formatDate(row.endTime) }}</strong><small>{{ formatClock(row.endTime) }}</small></span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="95">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="210">
          <template #default="{ row }">
            <div class="action-group">
              <el-button v-if="row.status === 0" text type="success" @click="publish(row)">发布预热</el-button>
              <template v-if="row.status === 1">
                <el-button text type="warning" @click="reheat(row)">校准预热</el-button>
                <el-button text type="danger" @click="offline(row)">下线</el-button>
              </template>
              <span v-if="row.status === 2" class="action-placeholder">—</span>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="dialogVisible" title="新增秒杀活动" width="540px">
      <el-form :model="form" label-width="110px">
        <el-form-item label="关联商品">
          <el-select v-model="form.productId" filterable placeholder="请选择已上架商品" style="width: 100%">
            <el-option
              v-for="p in products"
              :key="p.id"
              :label="`${p.name}（原价 ¥${yuan(p.price)}）`"
              :value="p.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="秒杀价(元)">
          <el-input-number v-model="form.seckillPriceYuan" :min="0.01" :precision="2" style="width: 100%" />
        </el-form-item>
        <el-form-item label="秒杀总库存">
          <el-input-number v-model="form.totalStock" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="每人限购(件)">
          <el-input-number v-model="form.perUserLimit" :min="1" style="width: 100%" />
        </el-form-item>
        <el-form-item label="活动时间窗">
          <el-date-picker
            v-model="form.timeRange"
            type="datetimerange"
            range-separator="至"
            start-placeholder="开始时间"
            end-placeholder="结束时间"
            value-format="YYYY-MM-DDTHH:mm:ss"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="success" :loading="saving" @click="submit">创建活动</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import {
  ElButton, ElDatePicker, ElDialog, ElForm, ElFormItem, ElInputNumber,
  ElMessage, ElOption, ElProgress, ElSelect, ElTable, ElTableColumn,
  ElTag
} from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import {
  createSeckill,
  getAdminProducts,
  getAdminSeckillList,
  offlineSeckill,
  publishSeckill,
  reheatSeckill
} from '../api'

const list = ref([])
const products = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const seckillStats = computed(() => ({
  active: list.value.filter((item) => item.status === 1).length,
  ended: list.value.filter((item) => item.status === 2).length,
  stock: list.value.reduce((sum, item) => sum + (item.availableStock || 0), 0)
}))

const form = reactive({
  productId: null,
  seckillPriceYuan: 1,
  totalStock: 20,
  perUserLimit: 1,
  timeRange: []
})

function yuan(fen) {
  return ((fen || 0) / 100).toFixed(2)
}

function formatTime(val) {
  return (val || '').replace('T', ' ')
}

function formatDate(val) {
  return formatTime(val).slice(0, 10)
}

function formatClock(val) {
  return formatTime(val).slice(11)
}

function statusText(status) {
  return { 0: '未上线', 1: '进行中', 2: '已结束' }[status] || '-'
}

function statusType(status) {
  return { 0: 'info', 1: 'warning', 2: 'info' }[status] || 'info'
}

function stockPercent(row) {
  if (!row.totalStock) return 0
  return Math.min(100, Math.round(((row.availableStock || 0) / row.totalStock) * 100))
}

function pad(n) {
  return String(n).padStart(2, '0')
}

function toLocalIso(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

function openCreate() {
  const now = new Date()
  const end = new Date(now.getTime() + 2 * 3600 * 1000)
  form.productId = products.value[0]?.id || null
  form.seckillPriceYuan = 9.9
  form.totalStock = 20
  form.perUserLimit = 1
  form.timeRange = [toLocalIso(now), toLocalIso(end)]
  dialogVisible.value = true
}

async function load() {
  list.value = (await getAdminSeckillList()) || []
}

async function submit() {
  if (!form.productId || !form.timeRange || form.timeRange.length !== 2) {
    ElMessage.warning('请选择商品和活动时间窗')
    return
  }
  saving.value = true
  try {
    await createSeckill({
      productId: form.productId,
      seckillPrice: Math.round(form.seckillPriceYuan * 100),
      totalStock: form.totalStock,
      perUserLimit: form.perUserLimit,
      startTime: form.timeRange[0],
      endTime: form.timeRange[1]
    })
    ElMessage.success('秒杀活动已创建，请点击「发布预热」')
    dialogVisible.value = false
    await load()
  } finally {
    saving.value = false
  }
}

async function publish(row) {
  await publishSeckill(row.id)
  ElMessage.success('已发布并预热库存到 Redis')
  await load()
}

async function reheat(row) {
  await reheatSeckill(row.id)
  ElMessage.success('已按数据库校准并重刷 Redis 预热缓存')
  await load()
}

async function offline(row) {
  await offlineSeckill(row.id)
  ElMessage.success('秒杀活动已下线')
  await load()
}

onMounted(async () => {
  const prodPage = await getAdminProducts({ pageNo: 1, pageSize: 100, status: 1 })
  products.value = prodPage?.list || []
  await load()
})
</script>

<style scoped>
.origin-price {
  margin-left: 7px;
  color: var(--color-muted);
  font-size: 11px;
  text-decoration: line-through;
}
.stock-copy {
  margin-bottom: 6px;
  font-family: var(--font-display);
  font-variant-numeric: tabular-nums;
  font-size: 13px;
}
.time-range {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  gap: 8px;
  color: var(--color-text);
  font-family: var(--font-display);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.time-part strong,
.time-part small {
  display: block;
  white-space: nowrap;
}
.time-part strong {
  font-size: 11px;
}
.time-part small {
  color: var(--color-muted);
  font-size: 10px;
}
.time-range i {
  color: var(--color-muted);
  font-family: var(--font-body);
  font-style: normal;
}
.action-placeholder {
  color: var(--color-muted);
}
</style>
