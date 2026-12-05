<template>
  <section class="page" data-module="training-flow">
    <header class="page-head">
      <div>
        <h2>标准学习签收与补考安排</h2>
        <p class="page-desc">
          勘误发布后逐人下发学习签收；补考请求默认保留原场，原场释放时通知等座学员。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="reload-flow" type="button" @click="reloadAll">刷新</button>
      </div>
    </header>

    <p v-if="errorMessage" role="alert" class="error-text">{{ errorMessage }}</p>
    <p v-if="banner" role="status" class="flow-banner">{{ banner }}</p>

    <!-- 考试场次与等座 -->
    <section class="flow-section">
      <h3>考试场次</h3>
      <div class="session-grid">
        <article v-for="session in sessions" :key="session.场次编号" class="session-card">
          <div class="session-head">
            <strong>{{ session.场次编号 }} · {{ session.场次类型 }}</strong>
            <span class="tag">{{ session.日期 }} {{ session.时间段 }}</span>
          </div>
          <p class="muted">{{ session.考核内容 }}</p>
          <p class="session-meta">
            {{ session.地点 }} · 容量 {{ session.容量 }} · 已占位 {{ session.已占位 }} ·
            剩余 {{ session.剩余 }}
            <span v-if="session.预留新考位"> · 预留新考位 {{ session.预留新考位 }}</span>
          </p>
          <p class="session-meta">
            占位：{{ session.占位学员.join('、') || '—' }}；等座：{{ session.等座学员.join('、') || '—' }}
          </p>
        </article>
      </div>
    </section>

    <div class="flow-columns">
      <!-- 勘误影响范围与发布 -->
      <section class="flow-section">
        <h3>勘误发布与逐人送达</h3>
        <div v-for="errata in errata" :key="errata.id" class="flow-card">
          <p>
            <strong>{{ errata.勘误编号 }}</strong> · {{ errata.标准编号 }} {{ errata.原版本 }}→{{ errata.新版本 }}
            <span class="tag">{{ errata.status }}</span>
          </p>
          <p class="muted">受影响工艺：{{ errata.受影响工艺 }}；受影响条款：{{ errata.受影响条款 }}</p>
          <table v-if="impact[errata.id]" class="mini-table">
            <thead><tr><th>学习者</th><th>班组</th><th>已有新学习证明</th><th>新版本签收</th></tr></thead>
            <tbody>
              <tr v-for="person in impact[errata.id]!.学员" :key="person.学习者">
                <td>{{ person.学习者 }}</td>
                <td>{{ person.班组 }}</td>
                <td>{{ person.已有新学习证明 ? '是' : '否' }}</td>
                <td>{{ person.新版本签收.join('、') || '—' }}</td>
              </tr>
            </tbody>
          </table>
          <button class="btn primary" type="button" :disabled="busy"
                  :data-testid="`publish-errata-${errata.id}`" @click="onPublish(errata.id)">
            发布勘误并逐人下发签收
          </button>
        </div>
      </section>

      <!-- 补训名单 -->
      <section class="flow-section">
        <h3>补训名单（仅受影响工艺且缺新学习证明）</h3>
        <table class="mini-table">
          <thead><tr><th>学习者</th><th>班组</th><th>应学条款</th><th>学习义务</th></tr></thead>
          <tbody>
            <tr v-for="candidate in candidates" :key="candidate.学习者">
              <td>{{ candidate.学习者 }}</td>
              <td>{{ candidate.班组 }}</td>
              <td>{{ candidate.应学条款 }}</td>
              <td>{{ candidate.学习义务 }}</td>
            </tr>
            <tr v-if="!candidates.length"><td colspan="4" class="empty-state">当前没有需要补训的学员</td></tr>
          </tbody>
        </table>
        <p class="muted">已排除：{{ excluded.join('、') || '无' }}</p>
        <button class="btn" type="button" :disabled="busy || !candidates.length"
                data-testid="schedule-training" @click="onScheduleTraining">
          安排补训并生成培训记录
        </button>
      </section>
    </div>

    <!-- 学习签收逐人提交与回查 -->
    <section class="flow-section">
      <h3>学习签收逐人回查</h3>
      <div class="filter-bar">
        <label class="filter-item">
          <span>学习者</span>
          <input v-model="ackLearner" data-testid="ack-learner" placeholder="如 乙" />
        </label>
        <button class="btn" type="button" data-testid="ack-query" @click="loadAcks">查询签收</button>
      </div>
      <table class="mini-table">
        <thead>
          <tr><th>签收单号</th><th>学习者</th><th>版本</th><th>版本快照</th><th>确认条款</th>
            <th>签收状态</th><th>纸质</th><th>抵用</th><th>送达</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="ack in acks" :key="ack.签收单号" :data-testid="`ack-row-${ack.签收单号}`">
            <td>{{ ack.签收单号 }}</td>
            <td>{{ ack.学习者 }}</td>
            <td>{{ ack.标准版本 }}</td>
            <td>{{ ack.版本快照 }}<small class="muted">（{{ ack.版本快照记录?.签发日期 ?? '—' }}）</small></td>
            <td>{{ ack.确认条款 || '—' }}</td>
            <td>{{ ack.签收状态 }}</td>
            <td>{{ ack.纸质签收状态 }}</td>
            <td>{{ ack.抵用次数 }}</td>
            <td>{{ ack.送达记录.map((d) => d.送达渠道).join('、') || '—' }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`submit-ack-${ack.签收单号}`"
                      @click="onSubmitAck(ack)">
                提交签收
              </button>
              <button class="link" type="button" :data-testid="`submit-partial-ack-${ack.签收单号}`"
                      @click="onSubmitAck(ack, '5.2')">
                仅确认 5.2
              </button>
              <button class="link" type="button" :data-testid="`paper-ack-${ack.签收单号}`"
                      @click="onPaperAck(ack)">
                补交纸质
              </button>
            </td>
          </tr>
          <tr v-if="!acks.length"><td colspan="10" class="empty-state">输入学习者后查询逐人签收</td></tr>
        </tbody>
      </table>
    </section>

    <!-- 补考请求与考位 -->
    <section class="flow-section">
      <h3>补考请求与考位安排</h3>
      <table class="mini-table">
        <thead><tr><th>请求</th><th>学习者</th><th>允许场次</th><th>安排场次</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="request in requests" :key="request.id">
            <td>{{ request.请求编号 }}</td>
            <td>{{ request.学习者 }}</td>
            <td>{{ request.允许场次 }}</td>
            <td>{{ request.安排场次 || '—' }}</td>
            <td>{{ request.status }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`arrange-${request.请求编号}`"
                      @click="onArrange(request)">
                按请求自动安排
              </button>
              <button class="link" type="button" :data-testid="`arrange-s02-${request.请求编号}`"
                      @click="onArrange(request, 'S-02')">
                转入 S-02
              </button>
            </td>
          </tr>
          <tr v-if="!requests.length"><td colspan="6" class="empty-state">暂无补考请求</td></tr>
        </tbody>
      </table>

      <h4>当前预约与占位</h4>
      <table class="mini-table">
        <thead><tr><th>预约</th><th>学习者</th><th>场次</th><th>状态</th><th>占位</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="booking in bookings" :key="booking.id">
            <td>{{ booking.预约编号 }}</td>
            <td>{{ booking.学习者 }}</td>
            <td>{{ booking.场次编号 }}</td>
            <td>{{ booking.status }}</td>
            <td>{{ booking.是否占位 ? '是' : '否' }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`release-${booking.预约编号}`"
                      @click="onRelease(booking)">
                释放考位
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 两张报名页 -->
    <section class="flow-section">
      <h3>学员报名页</h3>
      <div class="flow-columns">
        <article v-for="page in registrationPages" :key="page.learner" class="flow-card"
                 :data-testid="`registration-${page.learner}`">
          <h4>{{ page.learner }} · {{ page.班组 }}（原班组 {{ page.原班组 }}）</h4>
          <p class="muted">本周 {{ page.week.start }} 至 {{ page.week.end }}</p>
          <ul class="registration-list">
            <li>
              本周实际可考场次：{{ page.this_week_testable_count }} 场
              <span v-for="item in page.this_week_testable" :key="item.场次编号" class="tag">
                {{ item.场次编号 }} {{ item.日期 }}
              </span>
            </li>
            <li data-testid="original-session-status">
              原短场 S-01：{{ page.original_short_session?.can_claim ? '可领取' : '不可领取' }}
              （{{ page.original_short_session?.reason }}，剩余 {{ page.original_short_session?.剩余 }}，
              等座序号 {{ page.original_short_session?.等座序号 }}）
            </li>
            <li>占位：{{ page.holds.map((h) => h.场次编号).join('、') || '无' }}；
              等座：{{ page.waitlists.map((w) => `${w.场次编号}#${w.排队序号}`).join('、') || '无' }}</li>
            <li>未完成学习义务：{{ page.summary.未完成学习义务 }}</li>
          </ul>
          <p v-if="page.notifications.length" class="muted">
            最近通知：{{ page.notifications[page.notifications.length - 1].通知内容 }}
          </p>
          <button v-if="page.holds.length === 0"
                  class="btn" type="button" :data-testid="`waitlist-${page.learner}`"
                  @click="onWaitlist(page.learner)">
            {{ page.waitlists.length ? '再次提交等座预约请求（幂等）' : '提交原短场预约请求' }}
          </button>
        </article>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  arrangeMakeup,
  listEntries,
  loadAcknowledgments,
  loadBookings,
  loadDeliveries,
  loadErrataImpact,
  loadMakeupCandidates,
  loadMakeupRequests,
  loadRegistration,
  loadSessions,
  publishErrata,
  releaseBooking,
  requestWaitlist,
  scheduleMakeupTraining,
  submitAck,
  submitPaperAck,
} from '@/api/backend-service'
import { moduleMeta } from '@/data/modules'

const erratas = moduleMeta('standard_errata')

type ErrataRow = { id: number; 勘误编号: string; 标准编号: string; 原版本: string; 新版本: string; 受影响工艺: string; 受影响条款: string; status: string }

const sessions = ref<Awaited<ReturnType<typeof loadSessions>>['items']>([])
const errata = ref<ErrataRow[]>([])
const impact = ref<Record<number, Awaited<ReturnType<typeof loadErrataImpact>>>>({})
const candidates = ref<Awaited<ReturnType<typeof loadMakeupCandidates>>['items']>([])
const excluded = ref<string[]>([])
const acks = ref<Awaited<ReturnType<typeof loadAcknowledgments>>['items']>([])
const deliveries = ref<Awaited<ReturnType<typeof loadDeliveries>>['items']>([])
const requests = ref<Awaited<ReturnType<typeof loadMakeupRequests>>['items']>([])
const bookings = ref<Awaited<ReturnType<typeof loadBookings>>['items']>([])
const registrationPages = ref<Awaited<ReturnType<typeof loadRegistration>>[]>([])

const ackLearner = ref('乙')
const errorMessage = ref('')
const banner = ref('')
const busy = ref(false)

function fail(error: unknown) {
  errorMessage.value = error instanceof Error ? error.message : '操作失败'
}

async function reloadAll() {
  errorMessage.value = ''
  try {
    const [sessionData, errataPage, candidateData, requestData, bookingData] = await Promise.all([
      loadSessions(),
      listEntries('standard_errata'),
      loadMakeupCandidates(),
      loadMakeupRequests(),
      loadBookings(),
    ])
    sessions.value = sessionData.items
    errata.value = errataPage.items as unknown as ErrataRow[]
    candidates.value = candidateData.items
    excluded.value = candidateData.excluded.map((item) => `${item.学习者}（${item.原因}）`)
    requests.value = requestData.items
    bookings.value = bookingData.items
    impact.value = {}
    for (const row of errata.value) {
      impact.value[row.id] = await loadErrataImpact(row.id)
    }
    await Promise.all([loadAcks(), loadPage('乙'), loadPage('丙')])
  } catch (error) {
    fail(error)
  }
}

async function loadAcks() {
  try {
    const payload = await loadAcknowledgments(ackLearner.value ? { learner: ackLearner.value } : {})
    acks.value = payload.items
    deliveries.value = (await loadDeliveries(ackLearner.value ? { learner: ackLearner.value } : {})).items
  } catch (error) {
    fail(error)
  }
}

async function loadPage(learner: string) {
  try {
    const page = await loadRegistration(learner)
    const index = registrationPages.value.findIndex((item) => item.learner === learner)
    if (index >= 0) registrationPages.value[index] = page
    else registrationPages.value.push(page)
  } catch (error) {
    fail(error)
  }
}

async function run(action: () => Promise<{ ok: boolean; message: string }>) {
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await action()
    if (!result.ok) throw new Error(result.message)
    banner.value = result.message
    await reloadAll()
  } catch (error) {
    fail(error)
  } finally {
    busy.value = false
  }
}

function onPublish(errataId: number) {
  void run(() => publishErrata(errataId))
}

function onScheduleTraining() {
  void run(() => scheduleMakeupTraining())
}

function onSubmitAck(ack: { id: number; 签收单号: string; 学习义务?: { 应学条款?: string } | null },
                     clausesOverride?: string) {
  const clauses = clausesOverride || ack.学习义务?.应学条款 || '5.2；6.3'
  void run(() => submitAck(ack.id, clauses))
}

function onPaperAck(ack: { id: number; 签收单号: string }) {
  void run(() => submitPaperAck(ack.id))
}

function onArrange(request: { id: number; 请求编号: string }, sessionCode?: string) {
  void run(() => arrangeMakeup(request.id, sessionCode))
}

function onRelease(booking: { id: number; 预约编号: string; 学习者: string }) {
  void run(() => releaseBooking(booking.id, `释放 ${booking.学习者} 的 ${booking.预约编号}`))
}

function onWaitlist(learner: string) {
  void run(() => requestWaitlist(learner, 'S-01'))
}

onMounted(reloadAll)
</script>

<style scoped>
.flow-section { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 18px; }
.flow-section h3 { margin: 0 0 12px; }
.flow-columns { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
@media (max-width: 900px) { .flow-columns { grid-template-columns: 1fr; } }
.flow-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-bottom: 12px; }
.session-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }
.session-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
.session-head { display: flex; justify-content: space-between; gap: 8px; }
.session-meta { font-size: 12px; color: var(--muted); margin: 4px 0 0; }
.mini-table { width: 100%; border-collapse: collapse; margin: 8px 0; }
.mini-table th, .mini-table td { border-bottom: 1px solid #e2e8f0; padding: 6px 8px; font-size: 12px; text-align: left; }
.flow-banner { background: #ecfdf5; border: 1px solid #a7f3d0; padding: 8px 12px; border-radius: 8px; }
.registration-list { padding-left: 18px; font-size: 13px; line-height: 1.8; }
.registration-list li { margin-bottom: 4px; }
</style>
