import { useEffect, useState } from 'react'
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { get, usd, type Evaluation, type Summary } from './api'

// Colour follows the team, never its rank. "Unallocated" is deliberately neutral.
const TEAM_COLOURS: Record<string, string> = {
  Support: 'var(--series-1)', Search: 'var(--series-2)', Data: 'var(--series-3)',
  Growth: 'var(--series-4)', Unallocated: 'var(--series-none)',
}
const colour = (team: string) => TEAM_COLOURS[team] ?? 'var(--series-none)'
const tooltipStyle = {
  background: 'var(--surface)', border: '1px solid var(--grid)', borderRadius: 8, color: 'var(--text)',
}
const tick = { fill: 'var(--muted)', fontSize: 12 }

export function Gap({ data }: { data: Summary }) {
  const causes = data.causes.filter((c) => Math.abs(c.usd) >= 0.005)
    .sort((a, b) => Math.abs(b.usd) - Math.abs(a.usd))
  return (
    <section className="card">
      <h2>Why the tracker and the invoice differ by {usd(Math.abs(data.gap_usd))}</h2>
      <p className="muted">
        Bars to the right mean the invoice is higher than the tracker shows. Bars to the left mean the
        tracker overstates. The causes add up to the gap.
      </p>
      <ResponsiveContainer width="100%" height={causes.length * 38 + 30}>
        <BarChart data={causes} layout="vertical" margin={{ left: 8, right: 24 }}>
          <CartesianGrid horizontal={false} stroke="var(--grid)" />
          <XAxis type="number" tick={tick} tickFormatter={(v: number) => usd(v, 0)} stroke="var(--grid)" />
          <YAxis type="category" dataKey="label" width={210} tick={tick} stroke="var(--grid)" />
          <ReferenceLine x={0} stroke="var(--muted)" />
          <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'var(--hover)' }}
            formatter={(v) => [usd(Number(v)), 'Effect']} />
          <Bar dataKey="usd" barSize={18} radius={[0, 4, 4, 0]} isAnimationActive={false}>
            {causes.map((c) => (
              <Cell key={c.id} fill={c.usd >= 0 ? 'var(--over)' : 'var(--under)'} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <table>
        <thead><tr><th>Cause</th><th>How we know</th><th className="num">USD</th></tr></thead>
        <tbody>
          {causes.map((c) => (
            <tr key={c.id}>
              <td>{c.label}</td>
              <td><span className={`tag ${c.basis}`}>{c.basis}</span></td>
              <td className="num">{usd(c.usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

export function DailySpend({ data }: { data: Summary }) {
  const present = new Set(data.teams.map((t) => t.team))
  const teams = Object.keys(TEAM_COLOURS).filter((t) => present.has(t))
  return (
    <section className="card">
      <h2>Invoiced spend per day, by team</h2>
      <ResponsiveContainer width="100%" height={300}>
        <BarChart data={data.daily} margin={{ left: 8, right: 8 }} stackOffset="sign">
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="day" tick={tick} tickFormatter={(d: string) => String(Number(d.slice(8)))}
            stroke="var(--grid)" />
          <YAxis tick={tick} tickFormatter={(v: number) => usd(v, 0)} stroke="var(--grid)" />
          <Tooltip contentStyle={tooltipStyle} cursor={{ fill: 'var(--hover)' }}
            formatter={(v, name) => [usd(Number(v)), name]} />
          <Legend formatter={(v: string) => <span style={{ color: 'var(--text)' }}>{v}</span>} />
          {teams.map((t) => (
            <Bar key={t} dataKey={t} stackId="day" fill={colour(t)} stroke="var(--surface)"
              strokeWidth={1} isAnimationActive={false} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </section>
  )
}

export function Budgets({ data }: { data: Summary }) {
  return (
    <section className="card">
      <h2>Teams and budgets</h2>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Team</th><th className="num">Spent</th><th className="num">Projected</th>
              <th className="num">Budget</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {data.teams.map((t) => {
              const status = t.budget == null ? ['none', '– no budget']
                : t.spent > t.budget ? ['over', '▲ over budget']
                : t.projected > t.budget ? ['risk', '! on course to exceed']
                : ['ok', '✓ within budget']
              return (
                <tr key={t.team}>
                  <td><span className="swatch" style={{ background: colour(t.team) }} />{t.team}</td>
                  <td className="num">{usd(t.spent)}</td>
                  <td className="num">{usd(t.projected)}</td>
                  <td className="num">{t.budget == null ? '–' : usd(t.budget, 0)}</td>
                  <td><span className={`tag ${status[0]}`}>{status[1]}</span></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function Accuracy() {
  const [result, setResult] = useState<Evaluation>()
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState('')

  useEffect(() => {
    if (!busy) return
    get<Evaluation>('/api/evaluation')
      .then(setResult)
      .catch((e: Error) => setFailed(e.message))
      .finally(() => setBusy(false))
  }, [busy])

  return (
    <section className="card">
      <h2>How far can you trust this report?</h2>
      <p className="muted">
        The engine is run on synthetic months where each error was planted, so the true answer is known.
        This shows it can untangle these errors; it does not show how it does on a real bill.
      </p>
      {!result && (
        <button className="button" disabled={busy} onClick={() => { setFailed(''); setBusy(true) }}>
          {busy ? 'Scoring, this takes a little while…' : 'Run the test'}
        </button>
      )}
      {failed && <p role="alert">{failed}</p>}
      {result && (
        <>
          <p>
            Across {result.months} months,{' '}
            <strong>{(result.misattributed_share * 100).toFixed(2)}%</strong> of the planted dollars
            landed in the wrong cause.
          </p>
          <div className="scroll">
            <table>
              <thead>
                <tr><th>Cause</th><th>How we know</th><th className="num">Average true size</th>
                  <th className="num">Average error</th></tr>
              </thead>
              <tbody>
                {result.causes.map((c) => (
                  <tr key={c.id}>
                    <td>{c.label}</td>
                    <td><span className={`tag ${c.basis}`}>{c.basis}</span></td>
                    <td className="num">{usd(c.mean_true_usd)}</td>
                    <td className="num">{usd(c.mean_abs_error_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  )
}
