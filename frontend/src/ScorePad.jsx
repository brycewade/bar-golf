import { useState } from 'react'
import { fmtScore, fmtTime, ITEMS } from './lib.js'

// +/- counters for one player on one hole. Players may edit until the hole locks;
// admins may always edit (and their changes are flagged as corrections).
export default function ScorePad({ state, playerId, hole, now, act, admin, barName }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const row = state.players.find((p) => p.player_id === playerId)
  const rec = row?.holes[hole]
  const lockAt = state.event.locks[hole] && new Date(state.event.locks[hole])
  const locked = lockAt && now >= lockAt
  const editable = hole >= 1 && hole <= state.event.current_hole && (admin || !locked)
  const forOther = admin && playerId !== state.me?.id
  // Meal stops (holes 1 and 10) have no water or food penalty.
  const meal = !!state.schedule.holes[hole - 1]?.mealDurationMinutes
  const free = (field) => meal && (field === 'waters' || field === 'food')

  const lostBall = () =>
    confirm(
      `Lost ${forOther ? `${row.name}'s` : 'your'} ball? Hole ${hole} goes back to +1 (drinks and food on it are wiped).\n\nFinish a drink here to get back to even, or it's a DQ.`,
    ) && send('lost', 1)
  const undoLost = () =>
    confirm('Undo the lost ball? Wiped drinks are not restored. Add them back with +.') && send('lost', -1)
  // Lost the ball on this hole and still over even: a DQ once the round moves on.
  const atRisk = rec?.lost > 0 && rec.score > 0

  const send = async (field, delta) => {
    setBusy(true)
    setMsg(null)
    try {
      await act('POST', '/scores', {
        hole,
        ...(forOther ? { player_id: playerId } : {}),
        ...(field ? { field, delta } : {}),
      })
    } catch (e) {
      setMsg(e.message)
    } finally {
      setBusy(false)
    }
  }

  const clear = async () => {
    if (!confirm(`Clear ${row.name}'s hole ${hole}? It will count as not recorded (+1).`)) return
    try {
      await act('DELETE', `/scores/${playerId}/${hole}`)
    } catch (e) {
      setMsg(e.message)
    }
  }

  return (
    <div className="scorepad">
      {!rec ? (
        <div className="center">
          <p className="muted small">
            Not recorded yet. An unrecorded hole still counts +1, and skipping hole 18 means DNF.
          </p>
          {editable && (
            <button className="btn gold block big" disabled={busy} onClick={() => send(null, 0)}>
              ⛳ Check in{barName ? ` at ${barName}` : ''}
            </button>
          )}
        </div>
      ) : (
        <>
          <div className="hole-score">
            <span className="muted small">Hole score</span>
            <span className={`score-num ${rec.score < 0 ? 'under' : rec.score > 0 ? 'over' : ''}`}>
              {fmtScore(rec.score)}
            </span>
            {rec.admin_edited && <span className="chip">✓ Corrected by a course official</span>}
          </div>
          {ITEMS.map((it) => (
            <div key={it.field} className={`counter ${free(it.field) ? 'off' : ''}`}>
              <span className="counter-label">
                <span className="emoji">{it.emoji}</span>
                {it.label}
                <span className="muted small">
                  {' '}
                  {free(it.field) ? 'no penalty at a meal stop' : it.points > 0 ? `+${it.points}` : `\u2212${-it.points}`}
                </span>
              </span>
              <button
                className="round"
                aria-label={`Remove ${it.label}`}
                disabled={!editable || busy || rec[it.field] === 0}
                onClick={() => send(it.field, -1)}
              >
                −
              </button>
              <span className="count">{rec[it.field]}</span>
              <button
                className="round plus"
                aria-label={`Add ${it.label}`}
                disabled={!editable || busy || free(it.field)}
                onClick={() => send(it.field, 1)}
              >
                +
              </button>
            </div>
          ))}
          <div className="counter">
            <span className="counter-label">
              <span className="emoji">🤮</span>
              Lost ball
              <span className="muted small"> back to +1</span>
            </span>
            <button
              className="round"
              aria-label="Undo lost ball"
              disabled={!editable || busy || !rec.lost}
              onClick={undoLost}
            >
              −
            </button>
            <span className="count">{rec.lost}</span>
            <button className="round plus" aria-label="Lost ball" disabled={!editable || busy} onClick={lostBall}>
              +
            </button>
          </div>
          {atRisk && (
            <div className="banner error">
              {state.event.locks[hole]
                ? `🤮 Lost ball on hole ${hole} and left over even: disqualified.`
                : '🤮 Lost ball! Finish a drink at this hole to get back to even, or you\'re disqualified.'}
            </div>
          )}
        </>
      )}
      <div className="muted small center">
        {locked
          ? admin
            ? '🔒 Locked for players. Course officials can still edit.'
            : '🔒 Locked. Ask a course official to change it.'
          : lockAt
            ? `Locks at ${fmtTime(lockAt, state.schedule.timeZone)}`
            : null}
      </div>
      {admin && rec && (
        <button className="btn ghost small" onClick={clear}>
          Clear this hole
        </button>
      )}
      {msg && <div className="banner error">{msg}</div>}
    </div>
  )
}
