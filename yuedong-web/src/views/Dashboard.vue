<!--
  页面：今日概览（Dashboard）。
  路由：/（需要登录，见 router.js）。
  依赖接口：getTodayPoints（今日积分）、getMyRank（赛季排名）、getSignRecords（本月签到）、
  getSportRecords（最近运动记录）、sign（每日签到）。
-->
<template>
  <div class="dashboard">
    <section class="dash-hero" aria-labelledby="dashboard-title">
      <svg class="hero-track" viewBox="0 0 700 500" fill="none" aria-hidden="true">
        <path d="M710 420C510 420 510 90 300 90S120 350-30 350" />
        <path d="M730 460C510 460 530 130 310 130S130 390-30 390" />
        <path d="M750 500C510 500 550 170 320 170S140 430-30 430" />
      </svg>

      <div class="hero-copy">
        <div class="hero-kicker"><span></span>{{ todayLabel }} · DAILY MOVEMENT</div>
        <h1 id="dashboard-title">今天，也要<br /><em>认真动起来。</em></h1>
        <p>不必一次跑得很远。把每一次十分钟记下来，时间会给你答案。</p>
        <div class="hero-actions">
          <el-button type="success" size="large" @click="$router.push('/sport')">
            记录一次运动 <span class="button-arrow" aria-hidden="true">↗</span>
          </el-button>
          <el-button class="hero-sign" text :loading="signing" :disabled="signedToday" @click="doSign">
            {{ signedToday ? '今日已签到' : '先签到，热热身' }}
          </el-button>
        </div>
        <div class="hero-footnote">10 分钟 = 1 积分 <span>/</span> 每日运动上限 100 分</div>
      </div>

      <div class="hero-score" aria-label="今日积分">
        <div class="score-ring">
          <span class="score-index">NO. 001</span>
          <strong>{{ today.totalPoints || 0 }}</strong>
          <span class="score-unit">POINTS / 今日积分</span>
          <span class="score-state" :class="{ done: signedToday }">{{ signedToday ? '签到完成' : '等待签到' }}</span>
        </div>
        <span class="score-caption">EVERY MOVE COUNTS</span>
      </div>
    </section>

    <section class="metric-strip" aria-label="关键运动指标">
      <article class="metric-item">
        <span class="metric-no">01 / RANK</span>
        <div class="metric-main"><strong>{{ rank.myRank || '--' }}</strong><span>当前排名</span></div>
        <p>在赛季总榜中继续向上</p>
      </article>
      <article class="metric-item">
        <span class="metric-no">02 / SEASON</span>
        <div class="metric-main"><strong>{{ rank.myPoints || 0 }}</strong><span>赛季积分</span></div>
        <p>每次运动都在为赛季积累</p>
      </article>
      <article class="metric-item">
        <span class="metric-no">03 / STREAK</span>
        <div class="metric-main"><strong>{{ signInfo.continuousDays || 0 }}</strong><span>连续签到 / 天</span></div>
        <p>把运动变成稳定的日常</p>
      </article>
    </section>

    <div class="dashboard-grid">
      <section class="page-card recent-panel" v-loading="loading">
        <div class="section-heading">
          <div>
            <span class="section-kicker">ACTIVITY LOG</span>
            <h2>最近运动</h2>
          </div>
          <button type="button" class="text-link" @click="$router.push('/sport')">全部记录 <span>→</span></button>
        </div>
        <el-table :data="recent" empty-text="还没有运动记录，从第一次十分钟开始吧">
          <el-table-column prop="sportName" label="运动项目" min-width="130" />
          <el-table-column label="时长" width="120">
            <template #default="{ row }"><span class="duration-value">{{ Math.max(1, Math.round((row.duration || 0) / 60)) }}</span> 分钟</template>
          </el-table-column>
          <el-table-column prop="submitTime" label="提交时间" min-width="170" />
        </el-table>
      </section>

      <aside class="rule-card">
        <span class="section-kicker">SMALL STEPS</span>
        <h2>小步积累，<br />也算全力以赴。</h2>
        <div class="rule-equation"><strong>10</strong><span>分钟</span><i>=</i><strong>1</strong><span>积分</span></div>
        <p>从走路、骑行到力量训练，选择你喜欢的运动，让改变具体可见。</p>
        <button type="button" @click="$router.push('/points')">查看积分明细 <span>↗</span></button>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { ElButton, ElMessage, ElTable, ElTableColumn } from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import { getMyRank, getSignRecords, getSportRecords, getTodayPoints, sign } from '../api'

const today = ref({ totalPoints: 0, items: [] })
const rank = ref({ myRank: 0, myPoints: 0 })
const signInfo = ref({ continuousDays: 0, signedDays: [] })
const recent = ref([])
const signing = ref(false)
const loading = ref(true)

const todayLabel = computed(() => {
  const now = new Date()
  return `${now.getMonth() + 1} 月 ${now.getDate()} 日 · 周${'日一二三四五六'[now.getDay()]}`
})

const signedToday = computed(() => (signInfo.value.signedDays || []).includes(new Date().getDate()))

async function load() {
  loading.value = true
  try {
    const [t, r, s, records] = await Promise.all([
      getTodayPoints(),
      getMyRank(),
      getSignRecords(),
      getSportRecords({ pageNo: 1, pageSize: 5 })
    ])
    today.value = t || { totalPoints: 0 }
    rank.value = r || { myRank: 0, myPoints: 0 }
    signInfo.value = s || { continuousDays: 0, signedDays: [] }
    recent.value = records?.list || []
  } finally {
    loading.value = false
  }
}

async function doSign() {
  if (signedToday.value) return
  signing.value = true
  try {
    const res = await sign()
    ElMessage.success(`签到成功，获得 ${res.totalPoints} 积分`)
    await load()
  } finally {
    signing.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.dashboard {
  display: grid;
  gap: 24px;
}

.dash-hero {
  position: relative;
  isolation: isolate;
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(280px, 0.75fr);
  min-height: 410px;
  overflow: hidden;
  background: var(--color-primary-deep);
  border-radius: var(--radius-lg);
  color: var(--color-on-dark);
}

.dash-hero::before {
  content: "";
  position: absolute;
  z-index: -1;
  inset: 0;
  opacity: 0.12;
  background-image: linear-gradient(rgba(247, 244, 233, 0.18) 1px, transparent 1px),
    linear-gradient(90deg, rgba(247, 244, 233, 0.18) 1px, transparent 1px);
  background-size: 52px 52px;
  mask-image: linear-gradient(90deg, black, transparent 80%);
}

.hero-track {
  position: absolute;
  z-index: -1;
  right: -90px;
  bottom: -80px;
  width: min(64%, 700px);
  opacity: 0.28;
  pointer-events: none;
}

.hero-track path {
  stroke: var(--color-accent);
  stroke-width: 1.3;
}

.hero-copy {
  align-self: center;
  padding: clamp(32px, 4vw, 60px);
}

.hero-kicker,
.section-kicker,
.metric-no {
  font-family: var(--font-display);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.15em;
}

.hero-kicker {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 22px;
  color: var(--color-on-dark-muted);
}

.hero-kicker span {
  width: 7px;
  height: 7px;
  background: var(--color-accent);
  border-radius: 50%;
}

.hero-copy h1 {
  margin: 0;
  font-family: var(--font-serif);
  font-size: clamp(44px, 5vw, 72px);
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.065em;
}

.hero-copy h1 em {
  color: var(--color-accent);
  font-style: normal;
}

.hero-copy > p {
  max-width: 390px;
  margin: 22px 0 0;
  color: var(--color-on-dark-muted);
  line-height: 1.9;
}

.hero-actions {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 30px;
}

.hero-actions .el-button {
  min-height: 48px;
}

.button-arrow {
  margin-left: 12px;
  font-family: var(--font-display);
  font-size: 18px;
}

.hero-sign {
  color: var(--color-on-dark) !important;
}

.hero-sign:hover {
  color: var(--color-accent) !important;
}

.hero-sign.is-disabled {
  color: var(--color-on-dark-muted) !important;
}

.hero-footnote {
  margin-top: 22px;
  color: #8fa496;
  font-size: 11px;
  letter-spacing: 0.06em;
}

.hero-footnote span {
  margin: 0 9px;
  color: var(--color-accent);
}

.hero-score {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 36px;
}

.score-ring {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  width: min(24vw, 286px);
  min-width: 238px;
  aspect-ratio: 1;
  border: 1px solid rgba(247, 244, 233, 0.28);
  border-radius: 50%;
  box-shadow: 0 0 0 16px rgba(247, 244, 233, 0.025), 0 0 0 17px rgba(247, 244, 233, 0.08);
}

.score-ring::before,
.score-ring::after {
  content: "";
  position: absolute;
  border-radius: 50%;
}

.score-ring::before {
  top: -5px;
  width: 10px;
  height: 10px;
  background: var(--color-accent);
  box-shadow: 0 0 0 7px rgba(255, 120, 73, 0.15);
}

.score-ring::after {
  inset: 26px;
  border: 1px dashed rgba(247, 244, 233, 0.12);
}

.score-index,
.score-unit,
.score-caption {
  font-family: var(--font-display);
  letter-spacing: 0.13em;
}

.score-index {
  color: var(--color-on-dark-muted);
  font-size: 9px;
}

.score-ring strong {
  position: relative;
  z-index: 1;
  margin: 10px 0 4px;
  font-family: var(--font-display);
  font-size: clamp(72px, 8vw, 112px);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 0.95;
  letter-spacing: -0.08em;
}

.score-unit {
  color: var(--color-on-dark-muted);
  font-size: 9px;
}

.score-state {
  position: absolute;
  bottom: 30px;
  padding: 3px 10px;
  background: rgba(247, 244, 233, 0.08);
  border-radius: 99px;
  color: var(--color-on-dark-muted);
  font-size: 10px;
}

.score-state.done {
  background: var(--color-accent);
  color: var(--color-primary-deep);
}

.score-caption {
  margin-top: 32px;
  color: #8fa496;
  font-size: 9px;
}

.metric-strip {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.metric-item {
  min-width: 0;
  padding: 24px 28px;
  border-right: 1px solid var(--color-border);
}

.metric-item:last-child {
  border: 0;
}

.metric-no {
  color: var(--color-muted);
}

.metric-main {
  display: flex;
  align-items: baseline;
  gap: 14px;
  margin-top: 12px;
}

.metric-main strong {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: clamp(40px, 4vw, 58px);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1;
  letter-spacing: -0.055em;
}

.metric-main > span {
  color: var(--color-text);
  font-size: 12px;
  font-weight: 600;
}

.metric-item p {
  margin: 10px 0 0;
  color: var(--color-muted);
  font-size: 11px;
}

.dashboard-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(250px, 0.7fr);
  gap: 24px;
  align-items: stretch;
}

.recent-panel {
  min-width: 0;
}

.section-heading {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 22px;
}

.section-kicker {
  color: var(--color-accent-dark);
}

.section-heading h2,
.rule-card h2 {
  margin: 6px 0 0;
  color: var(--color-primary-deep);
  font-family: var(--font-serif);
  font-size: 25px;
  font-weight: 600;
  line-height: 1.45;
  letter-spacing: -0.04em;
}

.text-link {
  min-height: 44px;
  padding: 0;
  background: transparent;
  border: 0;
  color: var(--color-muted);
  cursor: pointer;
  font-size: 12px;
}

.text-link span {
  display: inline-block;
  margin-left: 7px;
  color: var(--color-accent-dark);
  transition: transform var(--dur-fast) ease-out;
}

.text-link:hover {
  color: var(--color-primary);
}

.text-link:hover span {
  transform: translateX(4px);
}

.duration-value {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 700;
}

.rule-card {
  position: relative;
  padding: 30px;
  overflow: hidden;
  background: #efede5;
  border: 1px solid var(--color-border-strong);
  border-radius: var(--radius-md);
}

.rule-card::after {
  content: "↗";
  position: absolute;
  right: -12px;
  top: -50px;
  color: rgba(23, 60, 48, 0.07);
  font-family: var(--font-display);
  font-size: 170px;
  line-height: 1;
}

.rule-equation {
  display: flex;
  align-items: baseline;
  gap: 7px;
  margin: 24px 0 16px;
  padding: 18px 0;
  border-top: 1px solid var(--color-border-strong);
  border-bottom: 1px solid var(--color-border-strong);
}

.rule-equation strong {
  color: var(--color-primary);
  font-family: var(--font-display);
  font-size: 42px;
  line-height: 1;
}

.rule-equation span {
  color: var(--color-muted);
  font-size: 11px;
}

.rule-equation i {
  margin: 0 auto;
  color: var(--color-accent-dark);
  font-family: var(--font-display);
  font-size: 22px;
  font-style: normal;
}

.rule-card p {
  margin: 0;
  color: var(--color-muted);
  font-size: 12px;
  line-height: 1.9;
}

.rule-card > button {
  display: flex;
  justify-content: space-between;
  width: 100%;
  min-height: 46px;
  margin-top: 22px;
  padding: 0;
  background: transparent;
  border: 0;
  color: var(--color-primary);
  cursor: pointer;
  font-size: 12px;
  font-weight: 700;
}

.rule-card > button span {
  color: var(--color-accent-dark);
  font-size: 18px;
}

@media (prefers-reduced-motion: no-preference) {
  .dash-hero {
    animation: dashboard-enter var(--dur-slow) var(--ease-out) both;
  }

  .metric-strip {
    animation: dashboard-enter var(--dur-slow) var(--ease-out) 90ms both;
  }

  .dashboard-grid {
    animation: dashboard-enter var(--dur-slow) var(--ease-out) 180ms both;
  }

  .score-ring {
    animation: score-enter 900ms var(--ease-out) 180ms both;
  }
}

@keyframes dashboard-enter {
  from { opacity: 0; transform: translateY(22px); }
  to { opacity: 1; transform: none; }
}

@keyframes score-enter {
  from { opacity: 0; transform: scale(0.82) rotate(-8deg); }
  to { opacity: 1; transform: none; }
}

@media (max-width: 1100px) {
  .dash-hero {
    grid-template-columns: minmax(0, 1.35fr) minmax(240px, 0.65fr);
  }

  .hero-copy {
    padding: 38px;
  }

  .score-ring {
    width: 220px;
    min-width: 0;
  }

  .dashboard-grid {
    grid-template-columns: 1fr;
  }

  .rule-card {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0 28px;
  }

  .rule-card .section-kicker,
  .rule-card h2 {
    grid-column: 1;
  }

  .rule-equation,
  .rule-card p {
    grid-column: 2;
  }

  .rule-equation {
    grid-row: 1 / 3;
    margin-top: 0;
  }

  .rule-card > button {
    grid-column: 2;
  }
}

@media (max-width: 760px) {
  .dash-hero {
    display: block;
    min-height: 0;
  }

  .hero-copy {
    padding: 32px 26px 20px;
  }

  .hero-copy h1 {
    font-size: clamp(40px, 11vw, 58px);
  }

  .hero-score {
    align-items: flex-start;
    padding: 12px 32px 36px;
  }

  .score-ring {
    width: 190px;
    align-self: flex-end;
  }

  .score-ring strong {
    font-size: 68px;
  }

  .score-state {
    bottom: 21px;
  }

  .score-caption {
    align-self: center;
    margin-top: 24px;
  }

  .metric-strip {
    grid-template-columns: 1fr;
  }

  .metric-item {
    display: grid;
    grid-template-columns: 80px 1fr;
    align-items: center;
    padding: 20px;
    border-right: 0;
    border-bottom: 1px solid var(--color-border);
  }

  .metric-main {
    margin: 0;
  }

  .metric-item p {
    display: none;
  }

  .metric-main strong {
    font-size: 40px;
  }

  .rule-card {
    display: block;
    padding: 26px;
  }

  .rule-equation {
    margin-top: 22px;
  }
}

@media (max-width: 480px) {
  .hero-actions {
    align-items: stretch;
    flex-direction: column;
    gap: 4px;
  }

  .hero-sign {
    align-self: flex-start;
  }

  .hero-score {
    padding: 4px 24px 30px;
  }

  .score-ring {
    width: 174px;
  }

  .metric-item {
    grid-template-columns: 64px 1fr;
  }

  .metric-main {
    gap: 10px;
  }

  .section-heading {
    align-items: flex-start;
  }
}
</style>
