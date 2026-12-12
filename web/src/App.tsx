import { useEffect, useState } from 'react'
import { get, usd, type Meta, type Summary } from './api'
import { Accuracy, Budgets, DailySpend, Gap } from './panels'

export default function App() {
  const [meta, setMeta] = useState<Meta>()
  const [month, setMonth] = useState('')
  const [data, setData] = useState<Summary>()
  const [error, setError] = useState('')

  useEffect(() => {
    get<Meta>('/api/months')
      .then((m) => {
        setMeta(m)
        // Open on the latest complete month, which tells the fuller story.
        setMonth(m.months[Math.max(0, m.months.length - 2)] ?? '')
      })
      .catch((e: Error) => setError(e.message))
  }, [])

  useEffect(() => {
    if (!month) return
    let stale = false
    setError('')
    get<Summary>(`/api/summary?month=${month}`)
      .then((s) => !stale && setData(s))
      .catch((e: Error) => !stale && setError(e.message))
    return () => { stale = true }
  }, [month])

  if (error) return <main><p role="alert">Could not load data: {error}</p></main>
  if (!meta || !data) return <main><p>Loading…</p></main>

  const unallocated = data.teams.find((t) => t.team === 'Unallocated')?.spent ?? 0
  return (
    <main>
      <header>
        <div>
          <h1>AI spend ledger</h1>
          <p className="muted">
            Who spent the model budget, and why your tracker disagrees with the bill.
          </p>
        </div>
        <div className="controls">
          <label>
            Month{' '}
            <select value={month} onChange={(e) => setMonth(e.target.value)}>
              {meta.months.map((m) => <option key={m}>{m}</option>)}
            </select>
          </label>
          <a className="button" href={`/api/focus?month=${month}`}>Download FOCUS CSV</a>
        </div>
      </header>
      {meta.synthetic && (
        <p className="banner">Synthetic demo data with deliberately planted tracking errors. Not real billing.</p>
      )}

      <section className="tiles" aria-label="Totals">
        <Tile label="Provider invoice" value={usd(data.invoice_usd)} note={`through ${data.as_of}`} />
        <Tile label="Your tracker says" value={usd(data.tracked_usd)}
          note={`${usd(data.gap_usd)} ${data.gap_usd >= 0 ? 'short of' : 'over'} the invoice`
            .replace('−', '')} />
        <Tile label="No owner" value={usd(unallocated)}
          note={`${((unallocated / data.invoice_usd) * 100).toFixed(1)}% of the invoice`} />
        <Tile label="Projected month end" value={usd(data.forecast.projected)}
          note="recent same-weekday average" />
      </section>

      <Gap data={data} />
      <DailySpend data={data} />
      <Budgets data={data} />
      <Accuracy />
      <footer className="muted">Stored in {meta.storage.join(' and ')}.</footer>
    </main>
  )
}

function Tile({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="card tile">
      <span className="muted">{label}</span>
      <strong>{value}</strong>
      <span className="muted small">{note}</span>
    </div>
  )
}
