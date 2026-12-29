import { useState } from 'react'
import { fmtScore } from './lib.js'

const STATUS = {
  pending_dnf: () => <span className="chip warn">Pending DNF</span>,
  dnf: (r) => <span className="chip danger">DNF {r.last_hole ? `after ${r.last_hole}` : ''}</span>,
  finished: () => <span className="chip gold">Finished</span>,
  dq: (r) => <span className="chip danger">DQ · lost ball on {r.dq_hole}</span>,
}

export default function Board({ state, me }) {
  const [open, setOpen] = useState(null)
  const { event, players } = state
  const current = event.current_hole

  if (!players.length) return <section className="card center muted">No players yet.</section>

  return (
    <section className="card flush">
      <div className="board-head">
        <span>
          {event.finished_at ? 'Final' : current ? `Through hole ${current}` : 'Before tee time'}
        </span>
        <span className="muted small">Lowest wins · tap a name for the card</span>
      </div>
      <ol className="board">
        {players.map((r) => (
          <li key={r.player_id} className={r.player_id === me?.id ? 'me' : ''}>
            <button className="board-row" onClick={() => setOpen(open === r.player_id ? null : r.player_id)}>
              <span className="rank">{r.rank ?? '–'}</span>
              <span className="grow">
                <span className="name">{r.name}</span>
                {STATUS[r.status]?.(r)}
              </span>
              <span className={`score-num ${r.score < 0 ? 'under' : r.score > 0 ? 'over' : ''}`}>
                {fmtScore(r.score)}
              </span>
            </button>
            {open === r.player_id && <Scorecard row={r} current={event.finished_at ? 18 : current} />}
          </li>
        ))}
      </ol>
    </section>
  )
}

function Scorecard({ row, current }) {
  const cell = (h) => {
    const rec = row.holes[h]
    if (h > current) return <td key={h} className="future" />
    if (row.status === 'dnf' && h > row.last_hole) return <td key={h} className="dnf">DNF</td>
    if (!rec) return <td key={h} className="unrec" title="Not recorded: +1">1</td>
    return (
      <td key={h} className={rec.score < 0 ? 'under' : rec.score > 0 ? 'over' : ''}>
        {rec.score}
        {rec.lost ? '🤮' : ''}
        {rec.admin_edited ? '*' : ''}
      </td>
    )
  }
  const nine = (start) => (
    <table className="card-table">
      <thead>
        <tr>{Array.from({ length: 9 }, (_, i) => <th key={i}>{start + i}</th>)}</tr>
      </thead>
      <tbody>
        <tr>{Array.from({ length: 9 }, (_, i) => cell(start + i))}</tr>
      </tbody>
    </table>
  )
  return (
    <div className="scorecard">
      {nine(1)}
      {nine(10)}
      <div className="muted tiny">
        Faded 1 = not recorded (+1) · 🤮 = lost ball · * = corrected by a course official
      </div>
    </div>
  )
}
