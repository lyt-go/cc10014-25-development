<template>
  <section class="page" data-testid="filing-workbench">
    <header class="page-head">
      <div>
        <h2>竣工备案缺件工作台</h2>
        <p class="page-desc">
          按竣工报告查找缺件并直接发起补件；档案归档接受补件后，入库结果同步到备案待办。
          备案以报告要求的附件是否齐全为准。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="back-to-report" @click="goBack">
          返回竣工总结
        </button>
        <button class="btn primary" type="button" data-testid="execute-filing" @click="executeFiling">
          执行备案
        </button>
      </div>
    </header>

    <form class="filter-bar" @submit.prevent="loadReport">
      <label class="filter-item">
        <span>报告编号</span>
        <input v-model.number="reportId" data-testid="report-id" type="number" min="1" />
      </label>
      <button class="btn" data-testid="load-report" type="submit">查找缺件</button>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </form>

    <template v-if="view">
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">报告状态</span>
          <strong class="stat-value">{{ view.report.status }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">必备附件</span>
          <strong class="stat-value">{{ view.required_count }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已入库</span>
          <strong class="stat-value">{{ view.archived_count }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">待补件</span>
          <strong class="stat-value" :class="{ alert: view.missing_count > 0 }">{{ view.missing_count }}</strong>
        </article>
      </div>

      <p class="status-legend" data-testid="filing-todo">备案待办：{{ view.filing_todo || '暂无' }}</p>

      <h3 class="section-title">附件要求（{{ view.required_count }}）</h3>
      <table class="data-table">
        <thead>
          <tr><th>附件名称</th><th>类型</th><th>要求</th><th>入库状态</th><th>对应档案</th><th>补件单</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="req in view.requirements"
            :key="req.id"
            :data-testid="`requirement-${req.id}`"
            :data-status="req.status"
          >
            <td>{{ req.附件名称 }}</td>
            <td>{{ req.附件类型 }}</td>
            <td>{{ req.必备 ? '必备' : '可选' }}</td>
            <td>{{ req.status }}</td>
            <td>{{ req.档案名称 || '—' }}</td>
            <td>{{ req.补件单号 || '—' }}</td>
            <td>
              <button
                v-if="!req.是否已入库 && !req.补件单号"
                class="link"
                type="button"
                :data-testid="`open-supplement-${req.id}`"
                @click="openSupplement(req)"
              >
                发起补件
              </button>
              <span v-else-if="req.补件状态">{{ req.补件状态 }}</span>
              <span v-else>—</span>
            </td>
          </tr>
        </tbody>
      </table>

      <h3 class="section-title">补件列表（{{ view.supplements.length }}）</h3>
      <table class="data-table">
        <thead>
          <tr><th>单号</th><th>附件</th><th>档案员</th><th>状态</th><th>采纳回执</th><th>提交记录</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="ticket in view.supplements" :key="ticket.单号" :data-testid="`ticket-${ticket.单号}`">
            <td>{{ ticket.单号 }}</td>
            <td>{{ ticket.附件名称 }}</td>
            <td>{{ ticket.档案员 }}</td>
            <td>{{ ticket.status }}</td>
            <td>{{ ticket.采纳回执 || '—' }}</td>
            <td>{{ ticket.提交记录.length }}</td>
            <td class="row-actions">
              <button
                v-if="ticket.status === '待补件'"
                class="link"
                type="button"
                :data-testid="`transfer-${ticket.单号}`"
                @click="transferTicket(ticket)"
              >
                转交档案员
              </button>
              <button
                v-if="ticket.status !== '已撤回'"
                class="link"
                type="button"
                :data-testid="`submit-${ticket.单号}`"
                @click="submitTicket(ticket)"
              >
                提交补件
              </button>
            </td>
          </tr>
          <tr v-if="!view.supplements.length">
            <td colspan="7" class="empty-state">暂无补件单</td>
          </tr>
        </tbody>
      </table>

      <h3 class="section-title">备案回执</h3>
      <div v-if="view.latest_receipt" class="receipt" data-testid="latest-receipt">
        <p>
          <strong>{{ view.latest_receipt.序号 }}</strong>
          · {{ view.latest_receipt.结论 }}
          · 核对 {{ view.latest_receipt.核对数 }} 份 / 入库 {{ view.latest_receipt.入库数 }} 份
          · 缺件 {{ view.latest_receipt.缺件数 }} 份
          <span class="muted">（{{ view.latest_receipt.生成时间 }}）</span>
        </p>
        <p class="receipt-line">
          本次核对档案：
          <span v-for="item in view.latest_receipt.核对档案" :key="item.requirement_id" class="chip" :class="item.状态 === '已入库' ? 'chip-ok' : 'chip-gap'">
            {{ item.附件名称 }}·{{ item.状态 }}
          </span>
        </p>
        <p v-if="view.latest_receipt.缺件.length" class="receipt-line">
          仍需补件：
          <span v-for="gap in view.latest_receipt.缺件" :key="gap.requirement_id" class="chip chip-gap">
            {{ gap.附件名称 }}（{{ gap.补件单号 }}）
          </span>
        </p>
        <p v-else class="receipt-line">附件齐全，本次备案无缺件。</p>
        <p v-if="receiptStale" class="hint">
          备案后附件有更新：回执保留本次核对口径，最新入库情况已同步到上方「备案待办」。
        </p>
      </div>
      <p v-else class="empty-state">尚无备案回执，先执行备案。</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  fetchFilingView,
  runAction,
  submitSupplement,
  transferSupplement,
  type FilingRequirement,
  type FilingView,
  type SupplementTicket,
} from '@/api/backend-service'

const route = useRoute()
const router = useRouter()
const reportId = ref<number>(Number(route.query.report_id) || 2)
const view = ref<FilingView | null>(null)
const errorMessage = ref('')

const receiptStale = computed(() => {
  const receipt = view.value?.latest_receipt
  if (!receipt) return false
  const checkedGap = receipt.核对档案.some((item) => item.状态 !== '已入库')
  return checkedGap && view.value?.missing_count === 0
})

function goBack() {
  void router.push('/completion_summary')
}

async function loadReport() {
  errorMessage.value = ''
  try {
    view.value = await fetchFilingView(Number(reportId.value))
  } catch (e) {
    view.value = null
    errorMessage.value = e instanceof Error ? e.message : '备案缺件读取失败'
  }
}

async function executeFiling() {
  errorMessage.value = ''
  try {
    const result = await runAction('completion_summary', Number(reportId.value), '执行备案')
    if (!result.ok) throw new Error(result.message)
    await loadReport()
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '执行备案失败'
  }
}

async function openSupplement(req: FilingRequirement) {
  errorMessage.value = ''
  try {
    const result = await runAction('completion_summary', Number(reportId.value), '发起补件', {
      requirement_id: req.id,
    } as Record<string, unknown>)
    if (!result.ok) throw new Error(result.message)
    await loadReport()
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '发起补件失败'
  }
}

async function transferTicket(ticket: SupplementTicket) {
  const target = window.prompt('转交给哪位档案员？', '赵档案')
  if (!target) return
  errorMessage.value = ''
  try {
    const result = await transferSupplement(ticket.单号, target)
    if (!result.ok) throw new Error(result.message)
    await loadReport()
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '转交补件失败'
  }
}

async function submitTicket(ticket: SupplementTicket) {
  const name = window.prompt('补件档案名称', `${ticket.附件名称}-补件`)
  if (!name) return
  errorMessage.value = ''
  try {
    const result = await submitSupplement(ticket.单号, {
      档案名称: name,
      归档人: ticket.档案员,
    })
    if (!result.ok) throw new Error(result.message)
    await loadReport()
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : '提交补件失败'
  }
}

onMounted(loadReport)
</script>

<style scoped>
.section-title { font-size: 14px; margin: 18px 0 8px; }
.stat-value.alert { color: #b42318; }
.receipt { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }
.receipt-line { margin: 6px 0; font-size: 13px; }
.chip { display: inline-block; margin: 0 4px 4px 0; padding: 2px 8px; border-radius: 10px; font-size: 12px; }
.chip-ok { background: #ecfdf3; color: #067647; }
.chip-gap { background: #fef3f2; color: #b42318; }
.muted { color: var(--muted); }
.hint { color: #b54708; font-size: 12px; margin: 6px 0 0; }
</style>
