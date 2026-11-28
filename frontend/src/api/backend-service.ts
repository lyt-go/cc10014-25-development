import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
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
  params: Record<string, unknown> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, params }),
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

export type DependentStatus = {
  module: string
  entry_id: number
  entry: Record<string, unknown>
  upstream: { module: string; id: number; name: string; status: string }[]
  downstream: { module: string; id: number; name: string; status: string }[]
}

export async function fetchDependentStatus(
  moduleKey: string,
  entryId: number,
): Promise<DependentStatus> {
  const response = await request(`/api/cross-module/dependent-status/${moduleKey}/${entryId}`)
  if (!response.ok) throw new Error('跨模块状态查询失败')
  return await response.json()
}

export async function fetchDependencyGraph(): Promise<{ nodes: unknown[]; edges: unknown[] }> {
  const response = await request('/api/cross-module/dependency-graph')
  if (!response.ok) throw new Error('依赖图加载失败')
  return await response.json()
}

// ── 竣工备案缺件 / 补件工作台 ──

export type FilingRequirement = {
  id: number
  附件名称: string
  附件类型: string
  来源模块: string
  来源记录: string
  必备: boolean
  status: string
  archive_id: number | null
  档案名称: string
  补件单号: string
  补件状态: string
  档案员: string
  入库批次: number | null
  入库时间: string
  是否已入库: boolean
}

export type SupplementTicket = {
  id: number
  单号: string
  报告编号: string
  report_id: number
  附件名称: string
  附件类型: string
  档案员: string
  status: string
  采纳回执: string
  提交记录: { 序号: number; 提交人: string; 档案名称: string; 时间: string; 结果: string }[]
  转交记录: { 序号: number; 原档案员: string; 接收档案员: string; 时间: string }[]
  备注说明: string
}

export type FilingReceipt = {
  id: number
  序号: string
  report_id: number
  结论: string
  核对档案: { requirement_id: number; 附件名称: string; 状态: string; 档案名称: string; 补件单号: string }[]
  核对数: number
  入库数: number
  缺件: { requirement_id: number; 附件名称: string; 补件单号: string; 档案员: string }[]
  缺件数: number
  生成时间: string
}

export type FilingView = {
  report: EntryRow
  report_id: number
  requirements: FilingRequirement[]
  archived: FilingRequirement[]
  missing: FilingRequirement[]
  complete: boolean
  required_count: number
  archived_count: number
  missing_count: number
  supplements: SupplementTicket[]
  latest_receipt: FilingReceipt | null
  receipts: FilingReceipt[]
  filing_todo: string
}

export async function fetchFilingView(reportId: number): Promise<FilingView> {
  const response = await request(`/api/completion-filing/shortages/${reportId}`)
  if (!response.ok) throw new Error('备案缺件读取失败')
  return await response.json()
}

export async function fetchFilingReceipts(reportId: number): Promise<{
  report_id: number
  status: string
  备案待办: string
  latest: FilingReceipt | null
  receipts: FilingReceipt[]
}> {
  const response = await request(`/api/completion-filing/receipts/${reportId}`)
  if (!response.ok) throw new Error('备案回执读取失败')
  return await response.json()
}

export async function submitSupplement(
  ticketNo: string,
  values: Record<string, string>,
): Promise<ActionResult & { entry?: SupplementTicket }> {
  const response = await request(`/api/completion-filing/supplements/${ticketNo}/submit`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function transferSupplement(
  ticketNo: string,
  archiveStaff: string,
): Promise<ActionResult & { entry?: SupplementTicket }> {
  const response = await request(`/api/completion-filing/supplements/${ticketNo}/transfer`, {
    method: 'POST',
    body: JSON.stringify({ 档案员: archiveStaff }),
  })
  return await response.json()
}

export async function fetchSupplements(params: {
  reportId?: number
  status?: string
  archiveStaff?: string
} = {}): Promise<{ items: SupplementTicket[]; total: number }> {
  const query = new URLSearchParams()
  if (params.reportId != null) query.set('report_id', String(params.reportId))
  if (params.status) query.set('status', params.status)
  if (params.archiveStaff) query.set('archive_staff', params.archiveStaff)
  const response = await request(`/api/completion-filing/supplements?${query.toString()}`)
  if (!response.ok) throw new Error('补件列表读取失败')
  return await response.json()
}
