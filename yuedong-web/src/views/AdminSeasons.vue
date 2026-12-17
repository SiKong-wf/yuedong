<!--
  页面：赛季管理（AdminSeasons）。
  路由：/admin/seasons（需要登录且角色为管理员，见 router.js）。
  依赖接口：getAdminSeasons（赛季列表）、createSeason（创建）、closeSeason（结束赛季）。
-->
<template>
  <div>
    <div class="toolbar">
      <div>
        <h2 class="page-title">赛季管理</h2>
        <div style="color: #64748b">赛季决定总榜边界，建议按月或按季度创建</div>
      </div>
      <el-button type="success" @click="dialogVisible = true">创建赛季</el-button>
    </div>

    <div class="admin-kpi-grid three">
      <article class="admin-kpi is-dark">
        <span class="admin-kpi-label">全部赛季</span>
        <strong class="admin-kpi-value">{{ seasons.length }}<small>个</small></strong>
        <span class="admin-kpi-note">已创建赛季周期</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">进行中</span>
        <strong class="admin-kpi-value">{{ seasonStats.active }}<small>个</small></strong>
        <span class="admin-kpi-note">当前总榜统计边界</span>
      </article>
      <article class="admin-kpi">
        <span class="admin-kpi-label">已结束</span>
        <strong class="admin-kpi-value">{{ seasonStats.ended }}<small>个</small></strong>
        <span class="admin-kpi-note">历史赛季</span>
      </article>
    </div>

    <section class="page-card">
      <div class="page-section-head">
        <div>
          <span class="section-kicker">SEASON TIMELINE</span>
          <h3>赛季时间线</h3>
        </div>
        <span>共 {{ seasons.length }} 个赛季</span>
      </div>
      <div v-if="seasons.length" class="season-list">
        <article v-for="(season, index) in seasons" :key="season.id" class="season-item" :class="{ active: season.status === 1 }">
          <span class="season-index">{{ String(index + 1).padStart(2, '0') }}</span>
          <div class="season-main">
            <span class="section-kicker">SEASON {{ season.id }}</span>
            <h3>{{ season.name }}</h3>
            <div class="season-range">
              <span>{{ season.beginDate }}</span><i>→</i><span>{{ season.endDate }}</span>
            </div>
          </div>
          <div class="season-duration">
            <strong>{{ seasonDays(season) }}<small>天</small></strong>
            <span>赛季周期</span>
          </div>
          <el-tag :type="season.status === 1 ? 'success' : 'info'" size="small">{{ seasonStatus(season.status) }}</el-tag>
          <el-button v-if="season.status === 1" text type="danger" @click="close(season)">结束赛季</el-button>
          <span v-else class="season-placeholder">{{ season.status === 0 ? '未开始' : '已归档' }}</span>
        </article>
      </div>
      <el-empty v-else description="还没有赛季" :image-size="72" />
    </section>

    <el-dialog v-model="dialogVisible" title="创建赛季" width="420px">
      <el-form label-width="90px">
        <el-form-item label="名称">
          <el-input v-model="form.name" placeholder="例如：2026年12月赛季" />
        </el-form-item>
        <el-form-item label="开始日期">
          <el-date-picker v-model="form.beginDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="结束日期">
          <el-date-picker v-model="form.endDate" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="success" :loading="saving" @click="submit">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import {
  ElButton, ElDatePicker, ElDialog, ElEmpty, ElForm, ElFormItem,
  ElInput, ElMessage, ElTag
} from 'element-plus'
// 赛季管理组件职责：创建赛季并结束进行中的赛季（赛季决定总榜统计边界）。
// 关键状态：seasons（赛季列表）、dialogVisible/saving（创建弹窗与提交状态）、
// form（名称与起止日期）；列表状态由行内 status 决定（1 进行中、0 未开始、其他已结束）。
import { computed, onMounted, reactive, ref } from 'vue'
import { closeSeason, createSeason, getAdminSeasons } from '../api'

const seasons = ref([])
const dialogVisible = ref(false)
const saving = ref(false)
const form = reactive({ name: '', beginDate: '', endDate: '' })
const seasonStats = computed(() => ({
  active: seasons.value.filter((season) => season.status === 1).length,
  ended: seasons.value.filter((season) => season.status === 2).length
}))

function seasonDays(season) {
  const begin = new Date(season.beginDate).getTime()
  const end = new Date(season.endDate).getTime()
  if (Number.isNaN(begin) || Number.isNaN(end)) return 0
  return Math.max(1, Math.round((end - begin) / 86400000) + 1)
}

function seasonStatus(status) {
  return status === 1 ? '进行中' : status === 0 ? '未开始' : '已结束'
}

// 加载全部赛季（数量较少，未做分页）
async function load() {
  seasons.value = await getAdminSeasons()
}

// 创建赛季：三项必填校验通过后提交，成功后清空表单并刷新列表
async function submit() {
  if (!form.name || !form.beginDate || !form.endDate) {
    ElMessage.warning('请填写完整')
    return
  }
  saving.value = true
  try {
    await createSeason({ ...form })
    ElMessage.success('创建成功')
    dialogVisible.value = false
    form.name = ''
    form.beginDate = ''
    form.endDate = ''
    await load()
  } finally {
    saving.value = false
  }
}

// 结束赛季：仅进行中的赛季可操作，结束后榜单不再累积该赛季积分
async function close(row) {
  await closeSeason(row.id)
  ElMessage.success('赛季已结束')
  await load()
}

onMounted(load)
</script>

<style scoped>
.season-list {
  display: grid;
  gap: 12px;
}
.season-item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto auto auto;
  align-items: center;
  gap: 22px;
  padding: 22px 24px;
  background: var(--color-surface-strong);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}
.season-item.active {
  background: var(--color-primary-deep);
  border-color: var(--color-primary-deep);
  color: var(--color-on-dark);
}
.season-index {
  color: var(--color-border-strong);
  font-family: var(--font-display);
  font-size: 26px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.season-item.active .season-index,
.season-item.active .section-kicker {
  color: var(--color-accent);
}
.season-main h3 {
  margin: 6px 0 8px;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.03em;
}
.season-item.active .season-main h3 {
  color: var(--color-on-dark);
}
.season-range {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--color-muted);
  font-family: var(--font-display);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.season-range i {
  color: var(--color-accent-dark);
  font-style: normal;
}
.season-item.active .season-range {
  color: var(--color-on-dark-muted);
}
.season-duration strong,
.season-duration span {
  display: block;
  text-align: right;
}
.season-duration strong {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: 28px;
  font-variant-numeric: tabular-nums;
}
.season-item.active .season-duration strong {
  color: var(--color-on-dark);
}
.season-duration strong small {
  margin-left: 4px;
  font-size: 10px;
}
.season-duration span,
.season-placeholder {
  color: var(--color-muted);
  font-size: 10px;
}
.season-item.active .season-duration span {
  color: var(--color-on-dark-muted);
}
@media (max-width: 760px) {
  .season-item {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 14px;
  }
  .season-duration,
  .season-item .el-tag,
  .season-item .el-button,
  .season-placeholder {
    grid-column: 2;
    justify-self: start;
  }
  .season-duration strong,
  .season-duration span {
    text-align: left;
  }
}
</style>
