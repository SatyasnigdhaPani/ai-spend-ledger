export type Cause = { id: string; label: string; basis: 'measured' | 'estimated' | 'remainder'; usd: number }
export type Team = { team: string; spent: number; budget: number | null; projected: number }
export type Summary = {
  month: string
  as_of: string
  invoice_usd: number
  tracked_usd: number
  gap_usd: number
  causes: Cause[]
  forecast: { actual_to_date: number; projected: number }
  teams: Team[]
  daily: Array<{ day: string } & Record<string, number | string>>
  models: { model: string; usd: number }[]
}
export type Meta = { months: string[]; storage: string[]; synthetic: boolean }
export type Evaluation = {
  months: number
  misattributed_share: number
  causes: { id: string; label: string; basis: string; mean_true_usd: number; mean_abs_error_usd: number }[]
}

export async function get<T>(path: string): Promise<T> {
  const response = await fetch(path)
  if (!response.ok) throw new Error(`${path} failed with ${response.status}`)
  return response.json() as Promise<T>
}

export const usd = (value: number, digits = 2) =>
  `${value < 0 ? '−' : ''}$${Math.abs(value).toLocaleString('en-US', {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  })}`
