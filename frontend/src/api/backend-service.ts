import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ── 标准学习签收 / 补考考位工作流 ────────────────────────────────

async function workflowJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const payload = await response.json()
  if (!response.ok) throw new Error(payload?.detail ?? '工作流接口返回异常')
  return payload as T
}

function postJson<T>(path: string, body: unknown): Promise<T> {
  return workflowJson<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export type WorkflowActionResult = { ok: boolean; message: string }

export type SessionView = {
  场次编号: string
  场次类型: string
  考核内容: string
  日期: string
  时间段: string
  地点: string
  容量: number
  预留新考位: number
  已占位: number
  剩余: number
  等座人数: number
  占位学员: string[]
  等座学员: string[]
}

export type ImpactLearner = {
  学习者: string
  所属工艺: string
  班组: string
  已有新学习证明: boolean
  新版本签收: string[]
}

export type MakeupCandidate = {
  学习者: string
  班组: string
  所属工艺: string
  勘误编号: string
  应学条款: string
  学习义务: string
  安排补训: boolean
}

export type AckRecord = {
  id: number
  签收单号: string
  学习者: string
  所属班组: string
  标准编号: string
  标准版本: string
  版本快照: string
  签收状态: string
  下发日期: string
  签收日期: string
  确认条款: string
  纸质签收状态: string
  抵用次数: number
  来源勘误: string
  版本快照记录: { 条款清单?: string; 签发日期?: string; 勘误编号?: string } | null
  送达记录: { 送达单号: string; 送达渠道: string; 送达状态: string; 下发日期: string }[]
  学习义务: { 义务编号: string; 应学条款: string; 已确认条款: string; status: string } | null
}

export type SessionRegistration = {
  场次编号: string
  场次类型: string
  日期: string
  时间段: string
  地点: string
  容量: number
  已占位: number
  剩余: number
  等座人数: number
  本周可考: boolean
  在本周内: boolean
  在允许范围: boolean
  已占位本人: boolean
  等座序号: number
  可领取原短场: boolean | null
  领取说明: string
}

export type RegistrationPage = {
  ok: boolean
  learner: string
  班组: string
  原班组: string
  所属工艺: string
  week: { start: string; end: string; today: string }
  sessions: SessionRegistration[]
  this_week_testable: { 场次编号: string; 日期: string; 时间段: string; 场次类型: string }[]
  this_week_testable_count: number
  original_short_session: {
    场次编号: string
    can_claim: boolean | null
    reason: string
    剩余: number
    等座序号: number
    held_by_me: boolean
  } | null
  holds: { 预约编号: string; 场次编号: string; status: string }[]
  waitlists: { 预约编号: string; 场次编号: string; 排队序号: number; status: string }[]
  allowed_sessions: string[]
  acknowledgments: AckRecord[]
  obligations: { 义务编号: string; status: string; 应学条款: string; 已确认条款: string }[]
  notifications: { 通知编号: string; 通知类型: string; 通知内容: string; 创建时间: string }[]
  summary: {
    占位场次数: number
    等座场次数: number
    本周实际可考场次: string[]
    未完成学习义务: number
  }
}

export function loadSessions(): Promise<{ items: SessionView[]; total: number }> {
  return workflowJson('/api/workflow/sessions')
}

export function loadErrataImpact(errataId: number): Promise<{
  ok: boolean
  受影响工艺: string
  受影响条款: string[]
  学员: ImpactLearner[]
}> {
  return workflowJson(`/api/workflow/errata/${errataId}/impact`)
}

export function publishErrata(errataId: number): Promise<WorkflowActionResult> {
  return postJson(`/api/workflow/errata/${errataId}/publish`, {})
}

export function loadMakeupCandidates(): Promise<{
  items: MakeupCandidate[]
  total: number
  excluded: { 学习者: string; 原因: string }[]
}> {
  return workflowJson('/api/workflow/makeup-candidates')
}

export function scheduleMakeupTraining(): Promise<WorkflowActionResult> {
  return postJson('/api/workflow/makeup-candidates/schedule', {})
}

export function loadAcknowledgments(params: Record<string, string> = {}): Promise<{
  items: AckRecord[]
  total: number
}> {
  return workflowJson(`/api/workflow/acknowledgments?${new URLSearchParams(params)}`)
}

export function submitAck(ackId: number, clauses: string): Promise<WorkflowActionResult> {
  return postJson(`/api/workflow/acknowledgments/${ackId}/submit`, {
    values: { 已学条款: clauses },
  })
}

export function submitPaperAck(ackId: number): Promise<WorkflowActionResult> {
  return postJson(`/api/workflow/acknowledgments/${ackId}/paper`, { values: {} })
}

export function loadDeliveries(params: Record<string, string> = {}): Promise<{
  items: { 送达单号: string; 签收单号: string; 学习者: string; 送达渠道: string; 送达状态: string; 下发日期: string }[]
  total: number
}> {
  return workflowJson(`/api/workflow/deliveries?${new URLSearchParams(params)}`)
}

export function loadRegistration(learner: string, weekOf?: string): Promise<RegistrationPage> {
  const query = weekOf ? `?week_of=${weekOf}` : ''
  return workflowJson(`/api/workflow/registration/${encodeURIComponent(learner)}${query}`)
}

export function releaseBooking(bookingId: number, reason: string): Promise<WorkflowActionResult> {
  return postJson(`/api/workflow/bookings/${bookingId}/release`, {
    values: { 释放原因: reason },
  })
}

export function requestWaitlist(learner: string, sessionCode: string): Promise<WorkflowActionResult> {
  return postJson('/api/workflow/waitlist', {
    values: { 学习者: learner, 场次编号: sessionCode },
  })
}

export function arrangeMakeup(requestId: number, sessionCode?: string): Promise<WorkflowActionResult> {
  return postJson(`/api/workflow/makeup-requests/${requestId}/arrange`, {
    values: sessionCode ? { 场次编号: sessionCode } : {},
  })
}

export function submitMakeupRequest(
  learner: string,
  allowedSessions: string,
  extra: Record<string, unknown> = {},
): Promise<WorkflowActionResult> {
  return postJson('/api/workflow/makeup-requests', {
    values: { 学习者: learner, 允许场次: allowedSessions, ...extra },
  })
}

export async function loadMakeupRequests(): Promise<{
  items: { id: number; 请求编号: string; 学习者: string; 允许场次: string; 安排场次: string; status: string }[]
  total: number
}> {
  const snapshot = await workflowJson<{
    makeup_requests: { id: number; 请求编号: string; 学习者: string; 允许场次: string; 安排场次: string; status: string }[]
  }>('/api/workflow/snapshot')
  return { items: snapshot.makeup_requests, total: snapshot.makeup_requests.length }
}

export function loadBookings(params: Record<string, string> = {}): Promise<{
  items: { id: number; 预约编号: string; 学习者: string; 场次编号: string; status: string; 是否占位: boolean; 排队序号: number }[]
  total: number
}> {
  return workflowJson(`/api/workflow/bookings?${new URLSearchParams(params)}`)
}
