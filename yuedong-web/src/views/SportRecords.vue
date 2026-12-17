<!--
  页面：运动记录（SportRecords）。
  路由：/sport（需要登录，见 router.js）。
  依赖接口：getMySports（我的运动）、createSportRecord（提交记录）、
  getSportRecordPoints（按记录查实际积分）、deleteSportRecord（物理删除并扣回积分）、
  createMySport/updateMySport/deleteMySport/enableMySport（我的运动维护）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">运动记录</h2>
        <div style="color: #64748b">记录运动时长，每满 10 分钟获得 1 积分，每日上限 100 分</div>
      </div>
      <el-button type="success" @click="openCreate">记录运动</el-button>
    </div>

    <div class="summary-grid three">
      <article class="summary-card is-dark">
        <span class="summary-label">今日运动积分</span>
        <strong class="summary-value">{{ sportToday }}<small>/ {{ sportCap || 100 }}</small></strong>
        <div class="summary-progress" aria-hidden="true"><i :style="{ width: sportProgress + '%' }"></i></div>
        <span class="summary-note">每日运动积分额度</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">本页记录</span>
        <strong class="summary-value">{{ records.length }}<small>次</small></strong>
        <span class="summary-note">当前分页中的运动记录</span>
      </article>
      <article class="summary-card">
        <span class="summary-label">本页运动时长</span>
        <strong class="summary-value">{{ totalMinutes }}<small>分钟</small></strong>
        <span class="summary-note">按当前分页记录累计</span>
      </article>
    </div>

    <div class="sport-content">
      <section class="page-card">
        <div class="page-section-head">
          <div>
            <span class="section-kicker">ACTIVITY LOG</span>
            <h3>记录明细</h3>
          </div>
          <span>共 {{ page.total }} 条</span>
        </div>
        <el-table :data="records" empty-text="还没有运动记录">
          <el-table-column prop="sportName" label="运动" min-width="140" />
          <el-table-column label="时长" width="120">
            <template #default="{ row }">{{ formatMinutes(row.duration) }} 分钟</template>
          </el-table-column>
          <el-table-column label="积分" width="140">
            <template #default="{ row }">
              <span :class="['record-points', rowPoints(row).tone]">{{ rowPoints(row).text }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="submitTime" label="提交时间" min-width="170" />
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button text type="danger" @click="remove(row)">删除</el-button>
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

      <aside class="sport-guide">
        <span class="section-kicker">POINTS RULE</span>
        <h3>把时间，<br />换成看得见的积分。</h3>
        <div class="guide-equation"><strong>10</strong><span>分钟</span><i>=</i><strong>1</strong><span>积分</span></div>
        <ul>
          <li>每日运动积分上限 100 分</li>
          <li>单次最长记录 6 小时</li>
          <li>删除记录会同步扣回积分</li>
        </ul>
        <button type="button" @click="openCreate">记录一次运动 <span>↗</span></button>
      </aside>
    </div>

    <el-dialog v-model="dialogVisible" title="记录运动" width="480px">
      <el-empty v-if="!mySports.length" description="还没有我的运动，请先添加">
        <el-button type="success" @click="openNewSport">新增我的运动</el-button>
      </el-empty>
      <el-form v-else :model="form" label-width="100px">
        <el-form-item label="我的运动">
          <div class="type-row">
            <el-select v-model="form.userSportId" placeholder="请选择" style="flex: 1">
              <el-option
                v-for="s in mySports"
                :key="s.id"
                :label="s.icon ? s.icon + ' ' + s.name : s.name"
                :value="s.id"
              />
            </el-select>
            <el-button @click="openNewSport">新增</el-button>
            <el-button @click="openManage">管理</el-button>
          </div>
        </el-form-item>
        <el-form-item label="时长(分钟)">
          <el-input-number v-model="form.durationMinutes" :min="1" :max="360" style="width: 100%" />
          <div class="form-tip">单次最长 6 小时，按每满 10 分钟 1 分计算</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button v-if="mySports.length" type="success" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="sportDialogVisible" title="新增我的运动" width="420px">
      <el-form label-width="70px">
        <el-form-item label="名称">
          <el-input v-model="newSport.name" maxlength="20" show-word-limit placeholder="如：攀岩、跳绳" />
        </el-form-item>
        <el-form-item label="图标">
          <div class="icon-list">
            <button
              v-for="icon in iconChoices"
              :key="icon"
              type="button"
              class="icon-item"
              :class="{ active: newSport.icon === icon }"
              @click="newSport.icon = icon"
            >
              {{ icon }}
            </button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="sportDialogVisible = false">取消</el-button>
        <el-button type="success" :loading="sportSaving" @click="submitNewSport">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="manageVisible" title="管理我的运动" width="560px">
      <el-table :data="allMySports" empty-text="还没有自定义运动">
        <el-table-column label="名称" min-width="150">
          <template #default="{ row }">
            {{ row.icon ? row.icon + ' ' : '' }}{{ row.name }}
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 1 ? 'success' : 'info'" size="small">
              {{ row.status === 1 ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="190">
          <template #default="{ row }">
            <el-button v-if="row.status === 1" text @click="renameSport(row)">重命名</el-button>
            <el-button v-if="row.status === 1" text type="danger" @click="removeSport(row)">删除</el-button>
            <el-button v-else text type="success" @click="enableSport(row)">启用</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="form-tip" style="margin-top: 8px">
        已有运动记录的运动只能停用，历史记录会保留原名称。
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import {
  ElButton, ElDialog, ElEmpty, ElForm, ElFormItem, ElInput,
  ElInputNumber, ElMessage, ElMessageBox, ElOption, ElPagination, ElSelect,
  ElTable, ElTableColumn, ElTag
} from 'element-plus'
// 运动记录页组件职责：分页展示本人运动记录，提供「选择我的运动 + 时长」的提交入口与删除；
// 同时维护“我的运动”（新增、重命名、停用、启用）。
import { computed, onMounted, reactive, ref } from 'vue'
import {
  createMySport,
  createSportRecord,
  deleteMySport,
  deleteSportRecord,
  enableMySport,
  getMySports,
  getSportRecordPoints,
  getSportRecords,
  getTodayPoints,
  updateMySport
} from '../api'

const mySports = ref([])
const records = ref([])
// recordId -> 实际入账积分；缺失表示尚未入账或结算为 0 分
const pointsMap = ref({})
const sportToday = ref(0)
const sportCap = ref(0)
const totalMinutes = computed(() => records.value.reduce((sum, row) => sum + formatMinutes(row.duration), 0))
const sportProgress = computed(() => {
  const cap = sportCap.value || 100
  return Math.min(100, Math.round((sportToday.value / cap) * 100))
})
const dialogVisible = ref(false)
const saving = ref(false)
const page = reactive({ pageNo: 1, pageSize: 10, total: 0 })

const sportDialogVisible = ref(false)
const sportSaving = ref(false)
const newSport = reactive({ name: '', icon: '🧗' })
const iconChoices = ['🏃', '🚴', '🏋️', '🚶', '🧗', '🏊', '🤸', '⛹️', '🧘', '🏸', '🎾', '⚽', '🏀', '🥾', '🚣', '🤾']

const manageVisible = ref(false)
const allMySports = ref([])

// 新增表单：只提交我的运动 id 与时长（分钟）
const form = reactive({
  userSportId: null,
  durationMinutes: 30
})

// 秒转分钟展示，不足 1 分钟按 1 分钟显示
function formatMinutes(seconds) {
  return Math.max(1, Math.round((seconds || 0) / 60))
}

// 判断提交时间是否为今天（submitTime 形如 yyyy-MM-dd HH:mm:ss）
function isToday(submitTime) {
  if (!submitTime) return false
  const now = new Date()
  const prefix = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  return submitTime.startsWith(prefix)
}

// 单条记录积分展示：优先展示实际入账值；未入账时按“时长不足 / 今日上限 / 计算中”推断
function rowPoints(row) {
  const actual = pointsMap.value[row.id]
  if (actual !== undefined) {
    return { text: actual > 0 ? `+${actual}` : '0', tone: actual > 0 ? 'positive' : 'muted' }
  }
  if ((row.duration || 0) < 600) {
    return { text: '0', tone: 'muted' }
  }
  if (isToday(row.submitTime)) {
    if (sportCap.value > 0 && sportToday.value >= sportCap.value) {
      return { text: '0（今日上限）', tone: 'warning' }
    }
    return { text: '计算中', tone: 'muted' }
  }
  // 历史记录仍无流水，通常是当日触达上限后结算为 0 分
  return { text: '0', tone: 'muted' }
}

// 打开新增弹窗：默认选中第一个“我的运动”
function openCreate() {
  form.userSportId = mySports.value[0]?.id ?? null
  form.requestId = null
  form.durationMinutes = 30
  dialogVisible.value = true
}

// 按当前分页参数拉取记录列表，并并行查询每条记录的实际积分与今日额度
async function load() {
  const [data, today] = await Promise.all([
    getSportRecords({ pageNo: page.pageNo, pageSize: page.pageSize }),
    getTodayPoints()
  ])
  records.value = data?.list || []
  page.total = data?.total || 0
  const sportItem = (today?.items || []).find((item) => item.type === 1)
  sportToday.value = today?.sportNetPoints ?? sportItem?.points ?? 0
  sportCap.value = sportItem?.maxPoints || 0
  await loadRecordPoints()
}

// 按当前页记录 id 批量取实际入账积分，构建 recordId -> points 映射
async function loadRecordPoints() {
  if (!records.value.length) {
    pointsMap.value = {}
    return
  }
  const list = await getSportRecordPoints(records.value.map((r) => r.id))
  const map = {}
  for (const item of list || []) {
    map[item.recordId] = item.points
  }
  pointsMap.value = map
}

// 积分到账轮询参数：MQ 消费通常几百毫秒内完成，最多补查 4 次（约 2.8 秒）
const POINTS_POLL_TIMES = 4
const POINTS_POLL_INTERVAL = 700

// 提交后等待异步积分到账：load() 时流水可能还没写入，若不补查页面会一直停在「计算中」，
// 用户必须手动刷新才能看到分数。这里只轮询可能产生积分的记录，避免无谓请求。
async function waitForPoints(createdId) {
  const pending = records.value
    .filter((row) => (row.duration || 0) >= 600) // 不足 10 分钟必然 0 分，后端不会写流水
    .filter((row) => pointsMap.value[row.id] === undefined) // 已入账的不再查
    .filter((row) => isToday(row.submitTime)) // 历史记录不会再有新流水
    .map((row) => row.id)
  // 已触达每日上限时当天不再产生流水，直接交给 rowPoints 展示「今日上限」
  if (!pending.length || (sportCap.value > 0 && sportToday.value >= sportCap.value)) {
    return
  }
  const remaining = new Set(pending)
  for (let i = 0; i < POINTS_POLL_TIMES && remaining.size; i++) {
    await new Promise((resolve) => setTimeout(resolve, POINTS_POLL_INTERVAL))
    const list = await getSportRecordPoints([...remaining])
    for (const item of list || []) {
      // 直接补进 pointsMap，表格的积分列会立即由「计算中」变为实际分数
      pointsMap.value[item.recordId] = item.points
      remaining.delete(item.recordId)
    }
  }
  // 同步一次今日积分，保证后续记录的「今日上限」推断使用最新值
  const today = await getTodayPoints()
  const sportItem = (today?.items || []).find((item) => item.type === 1)
  sportToday.value = today?.sportNetPoints ?? sportItem?.points ?? 0
  // 本页第一条即最新提交的记录，到账后给出明确反馈
  const latest = records.value.find(r => String(r.id) === String(createdId))
  const gained = latest ? pointsMap.value[latest.id] : undefined
  if (gained > 0) {
    ElMessage.success(`本次运动 +${gained} 分`)
  }
}

// 刷新启用中的我的运动
async function refreshMySports() {
  mySports.value = await getMySports()
}

// 提交运动记录：只传 userSportId + duration（秒）
async function submit() {
  if (!form.userSportId) {
    ElMessage.warning('请选择我的运动')
    return
  }
  if (!form.durationMinutes || form.durationMinutes < 1) {
    ElMessage.warning('时长必须大于0')
    return
  }
  if (form.durationMinutes > 360) {
    ElMessage.warning('单次运动时长不能超过6小时')
    return
  }
  saving.value = true
  let createdId
  try {
    const fingerprint = [form.userSportId, form.durationMinutes].join('/')
    if (fingerprint !== form.lastSubmission) form.requestId = null
    form.lastSubmission = fingerprint
    form.requestId ||= crypto.randomUUID()
    createdId = await createSportRecord({
      requestId: form.requestId,
      userSportId: form.userSportId,
      duration: form.durationMinutes * 60
    })
    ElMessage.success('记录成功，正在计算积分…')
    form.requestId = null
    dialogVisible.value = false
    page.pageNo = 1
    await load()
  } finally {
    saving.value = false
  }
  // 弹窗已关闭，积分要等 MQ 消费后才落库；后台补查结果，不占用按钮 loading 状态
  waitForPoints(createdId).catch(() => {})
}

// 删除记录：物理删除并同步扣回积分
async function remove(row) {
  await ElMessageBox.confirm('删除后该记录产生的积分会同步扣回，确定继续吗？', '提示', { type: 'warning' })
  await deleteSportRecord(row.id)
  ElMessage.success('已删除')
  await load()
}

// 打开“新增我的运动”弹窗
function openNewSport() {
  newSport.name = ''
  newSport.icon = '🧗'
  sportDialogVisible.value = true
}

// 创建我的运动：成功后刷新下拉并自动选中
async function submitNewSport() {
  const name = newSport.name.trim()
  if (name.length < 2 || name.length > 20) {
    ElMessage.warning('运动名称长度需在2~20字之间')
    return
  }
  sportSaving.value = true
  try {
    const id = await createMySport({ name, icon: newSport.icon })
    await refreshMySports()
    form.userSportId = id
    ElMessage.success('已添加，可直接使用')
    sportDialogVisible.value = false
    dialogVisible.value = true
  } finally {
    sportSaving.value = false
  }
}

// 打开“管理我的运动”，同时加载已停用项
async function openManage() {
  allMySports.value = await getMySports({ all: true })
  manageVisible.value = true
}

// 重命名：已有记录时后端会拒绝并提示
async function renameSport(row) {
  const { value } = await ElMessageBox.prompt('新的运动名称', '重命名', {
    inputValue: row.name,
    inputValidator: (v) => (v && v.trim().length >= 2 && v.trim().length <= 20) || '长度需在2~20字之间'
  })
  await updateMySport(row.id, { name: value.trim(), icon: row.icon })
  ElMessage.success('已重命名')
  await afterSportChanged(row.id)
}

// 删除：无记录物理删除，有记录转为停用
async function removeSport(row) {
  await ElMessageBox.confirm(`确定删除“${row.name}”吗？已有记录时将转为停用。`, '提示', { type: 'warning' })
  const msg = await deleteMySport(row.id)
  ElMessage.success(msg || '操作成功')
  await afterSportChanged(row.id)
}

// 重新启用已停用的运动
async function enableSport(row) {
  await enableMySport(row.id)
  ElMessage.success('已启用')
  await afterSportChanged(row.id)
}

// 我的运动变更后刷新下拉与管理列表；若当前选中项已不可用则清空
async function afterSportChanged(sportId) {
  await refreshMySports()
  if (form.userSportId === sportId && !mySports.value.some((s) => s.id === sportId)) {
    form.userSportId = mySports.value[0]?.id ?? null
  }
  allMySports.value = await getMySports({ all: true })
}

onMounted(async () => {
  await refreshMySports()
  await load()
})
</script>

<style scoped>
.sport-content {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(250px, 0.7fr);
  gap: 24px;
  align-items: start;
}
.sport-content .page-card {
  min-width: 0;
}
.table-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 18px;
}
.record-points {
  font-family: var(--font-display);
  font-size: 16px;
  font-variant-numeric: tabular-nums;
  font-weight: 700;
}
.record-points.positive {
  color: var(--color-primary);
}
.record-points.muted {
  color: var(--color-muted);
}
.record-points.warning {
  color: var(--color-accent-dark);
}
.sport-guide {
  position: relative;
  padding: 30px;
  overflow: hidden;
  background: #efede5;
  border: 1px solid var(--color-border-strong);
  border-radius: var(--radius-md);
}
.sport-guide::after {
  content: "10";
  position: absolute;
  right: -8px;
  top: -30px;
  color: rgba(23, 60, 48, 0.05);
  font-family: var(--font-display);
  font-size: 150px;
  font-weight: 800;
  line-height: 1;
  pointer-events: none;
}
.sport-guide h3 {
  position: relative;
  z-index: 1;
  margin: 8px 0 0;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 24px;
  font-weight: 600;
  line-height: 1.5;
  letter-spacing: -0.04em;
}
.guide-equation {
  display: flex;
  align-items: baseline;
  gap: 7px;
  margin: 24px 0 18px;
  padding: 18px 0;
  border-top: 1px solid var(--color-border-strong);
  border-bottom: 1px solid var(--color-border-strong);
}
.guide-equation strong {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: 42px;
  line-height: 1;
}
.guide-equation span {
  color: var(--color-muted);
  font-size: 11px;
}
.guide-equation i {
  margin: 0 auto;
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-size: 22px;
  font-style: normal;
}
.sport-guide ul {
  margin: 0;
  padding: 0;
  list-style: none;
}
.sport-guide li {
  position: relative;
  padding: 7px 0 7px 16px;
  color: var(--color-muted);
  font-size: 12px;
}
.sport-guide li::before {
  content: "";
  position: absolute;
  left: 0;
  top: 15px;
  width: 6px;
  height: 6px;
  background: var(--color-accent);
  border-radius: 50%;
}
.sport-guide button {
  display: flex;
  justify-content: space-between;
  width: 100%;
  min-height: 46px;
  margin-top: 18px;
  padding: 0;
  background: transparent;
  border: 0;
  color: var(--color-primary);
  cursor: pointer;
  font-size: 12px;
  font-weight: 700;
}
.sport-guide button span {
  color: var(--color-accent-dark);
  font-size: 18px;
}
.type-row {
  display: flex;
  gap: 8px;
  width: 100%;
}
.form-tip {
  margin-top: 8px;
  color: var(--color-muted);
  font-size: 12px;
  line-height: 1.7;
}
.icon-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.icon-item {
  width: 44px;
  height: 44px;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-size: 20px;
  line-height: 1;
  transition: transform var(--dur-fast) ease-out, border-color var(--dur-fast) ease-out;
}
.icon-item:hover {
  border-color: var(--color-primary);
  transform: translateY(-2px);
}
.icon-item.active {
  background: var(--color-accent-soft);
  border-color: var(--color-accent);
  box-shadow: 0 0 0 2px rgba(255, 120, 73, 0.12);
}
@media (max-width: 1000px) {
  .sport-content {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 520px) {
  .type-row {
    flex-wrap: wrap;
  }
  .type-row .el-select {
    flex-basis: 100%;
  }
}
</style>
