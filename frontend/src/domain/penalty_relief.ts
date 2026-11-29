import type { EntryRow } from '@/data/types'

// 罚息减免与费用冲账的业务规则（纯前端镜像，办理口径以后端服务为准）。
//
// 余额口径：可核减余额 = 罚息金额 − 减免金额（累计已核准，含待入账占用）；
// 入账口径：已入账减免 + 本轮入账 ≤ 罚息金额；同一核准回执只入账一次。

function toAmount(value: unknown): number {
  const num = Number(String(value ?? '').replace(',', ''))
  return Number.isFinite(num) ? Math.round(num * 100) / 100 : 0
}

/** 罚息单的可核减余额：下一笔减免按扣减后的余额办理。 */
export function reliefBalance(penalty: EntryRow): number {
  return Math.round((toAmount(penalty['罚息金额']) - toAmount(penalty['减免金额'])) * 100) / 100
}

/** 罚息单的剩余未冲减：已入账减免与本轮确认相加不得超过罚息金额。 */
export function outstandingAfterPosted(penalty: EntryRow): number {
  return Math.round((toAmount(penalty['罚息金额']) - toAmount(penalty['已入账减免'])) * 100) / 100
}

/** 申请人视角的下一步：部分核准（批准少于申请）等待原申请人确认。 */
export function applicantNextSteps(rows: EntryRow[]): string[] {
  return rows
    .filter((row) => row.status === '待申请人确认')
    .map(
      (row) =>
        `减免申请#${row.id}（${row['申请人']}）核准${row['核准金额']}元少于申请${row['申请金额']}元，待原申请人确认后按减少后的数额入账`,
    )
}

/** 费用经办视角的下一步：待冲账的减免待办按核准回执冲账入账。 */
export function feeHandlerNextSteps(rows: EntryRow[]): string[] {
  return rows
    .filter((row) => row.status === '待冲账')
    .map((row) => `冲账待办#${row.id} 可按核准回执${row['核准回执'] ?? '—'}冲账${row['费用金额']}元`)
}
