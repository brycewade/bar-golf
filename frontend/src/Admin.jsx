import { QRCodeSVG } from 'qrcode.react'
import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import ScorePad from './ScorePad.jsx'
import { api, fmtAgo, fmtDistance, fmtTime, mapLink } from './lib.js'

const ROSTER_REFRESH_MS = 15000
const STALE_MS = 20 * 60000

// Built for admins who are several holes in: big buttons, confirmations, an undo.
export default function Admin({ state, schedule, now, act }) {
  const [roster, setRoster] = useState(null)
  const [qr, setQr] = useState(null) // {title, link, note}
  const [msg, setMsg] = useState(null)
  const [editing, setEditing] = useState(null) // player id

  const loadRoster = useCallback(() => api('GET', '/admin/players').then(setRoster, (e) => setMsg(e.message)), [])
  useEffect(() => {
    loadRoster()
    const id = setInterval(() => document.visibilityState === 'visible' && loadRoster(), ROSTER_REFRESH_MS)
    return () => clearInterval(id)
  }, [loadRoster])

  const run = async (fn) => {
    setMsg(null)
    try {
      return await fn()
    } catch (e) {
      setMsg(e.message)
    }
  }

  return (
    <>
      {msg && <div className="banner error">{msg}</div>}
      <RoundControl state={state} schedule={schedule} act={act} run={run} />
      <GroupMessage state={state} schedule={schedule} act={act} run={run} />
      <AddPlayer
        onAdded={(p) => {
          loadRoster()
          setQr({ title: p.name, link: p.link, note: `Scan to play as ${p.name}` })
        }}
        run={run}
      />

      <section className="card">
        <h3>Players</h3>
        {!roster && <p className="muted">Loading…</p>}
        <ul className="roster">
          {roster?.players.map((p) => (
            <li key={p.id}>
              <div className="row between">
                <span className="name">
                  {p.name} {p.is_admin && <span className="chip gold">Admin</span>}
                </span>
                <span className="row">
                  <button className="btn small" onClick={() => setQr({ title: p.name, link: p.link, note: `Scan to play as ${p.name}` })}>
                    QR
                  </button>
                  <button className="btn small" onClick={() => setEditing(editing === p.id ? null : p.id)}>
                    Scores
                  </button>
                  <PlayerMenu player={p} run={run} reload={loadRoster} showQr={setQr} />
                </span>
              </div>
              <WhereIs player={p} now={now} tz={schedule.timeZone} />
              {editing === p.id && <ScoreEditor state={state} playerId={p.id} now={now} act={act} schedule={schedule} />}
            </li>
          ))}
        </ul>
      </section>

      {roster && (
        <section className="card">
          <h3>Spectator link</h3>
          <p className="muted small">Read-only leaderboard for friends and family. Anyone with it can watch.</p>
          <div className="row">
            <button className="btn gold" onClick={() => setQr({ title: 'Spectators', link: roster.viewer_link, note: 'Scan to follow the leaderboard', shared: true })}>
              Show spectator QR
            </button>
            <button
              className="btn ghost small"
              onClick={() =>
                confirm('Make a new spectator link? The old one (and any printed QR) stops working.') &&
                run(() => api('POST', '/admin/viewer-link/reset').then(loadRoster))
              }
            >
              Reset
            </button>
          </div>
        </section>
      )}

      {qr && <QrModal {...qr} onClose={() => setQr(null)} />}
    </>
  )
}

// "Did we lose Aiden?": when their app last checked in, and where, if they opted in.
function WhereIs({ player, now, tz }) {
  const seen = player.last_seen
  const stale = seen && now - new Date(seen) > STALE_MS
  const loc = player.location
  return (
    <div className="whereis tiny">
      <span className={stale ? 'stale' : 'muted'}>
        {seen ? `App open ${fmtAgo(seen, now)}` : 'Never opened the app'}
      </span>
      {loc ? (
        <>
          {' · '}📍 {fmtDistance(loc.dist_m)} from {loc.near_name} at {fmtTime(new Date(loc.at), tz)}{' '}
          <a href={mapLink(loc.lat, loc.lon)} target="_blank" rel="noreferrer">
            Map
          </a>
        </>
      ) : (
        <span className="muted">{player.share_location ? ' · Sharing, no spot yet' : ' · Location off'}</span>
      )}
    </div>
  )
}

function GroupMessage({ state, schedule, act, run }) {
  const [text, setText] = useState('')
  const send = async (e) => {
    e.preventDefault()
    if (!text.trim() || !confirm(`Send to everyone?\n\n${text.trim()}`)) return
    const ok = await run(() => act('POST', '/admin/messages', { text }))
    if (ok) setText('')
  }
  const remove = (m) =>
    confirm('Delete this message for everyone?') && run(() => act('POST', '/admin/messages/delete', { id: m.id }))
  return (
    <section className="card">
      <h3>Message everyone</h3>
      <form onSubmit={send}>
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Has anyone seen Sally? Did she get a ride home?"
          maxLength={280}
          rows={2}
        />
        <div className="row between">
          <span className="muted tiny">Shows on everyone's screen within about 10 seconds.</span>
          <button className="btn gold" disabled={!text.trim()}>
            Send
          </button>
        </div>
      </form>
      {state.messages.length > 0 && (
        <ul className="sent">
          {state.messages.map((m) => (
            <li key={m.id} className="row between">
              <span className="small grow">
                <span className="muted">
                  {m.author} · {fmtTime(new Date(m.created_at), schedule.timeZone)}:
                </span>{' '}
                {m.text}
              </span>
              <button className="btn ghost small" onClick={() => remove(m)}>
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function RoundControl({ state, schedule, act, run }) {
  const { current_hole: cur, finished_at: finished } = state.event
  const nextHole = schedule.holes[cur] // hole cur+1
  const send = (action, label) =>
    confirm(label) && run(() => act('POST', '/admin/event', { action, from_hole: cur }))

  return (
    <section className="card">
      <h3>Round</h3>
      <p>
        {finished ? 'The round is finished.' : cur === 0 ? 'Not started.' : `On hole ${cur}: ${schedule.holes[cur - 1].name}`}
      </p>
      {!finished && cur === 0 && (
        <button className="btn gold block big" onClick={() => send('start', 'Start the round at hole 1?')}>
          ⛳ Start the round
        </button>
      )}
      {!finished && cur >= 1 && cur < 18 && (
        <button
          className="btn gold block big"
          onClick={() => send('advance', `Move everyone to hole ${cur + 1}: ${nextHole.name}?`)}
        >
          ➡️ Move to hole {cur + 1}: {nextHole.name}
        </button>
      )}
      {!finished && cur === 18 && (
        <button
          className="btn gold block big"
          onClick={() => send('finish', 'Finish the round? Anyone without a hole 18 score becomes DNF.')}
        >
          🏁 Finish the round
        </button>
      )}
      {(cur >= 1 || finished) && (
        <button
          className="btn ghost small"
          onClick={() => send('back', finished ? 'Reopen the round (undo finish)?' : `Undo: go back to hole ${cur - 1}?`)}
        >
          ↩️ Undo last move
        </button>
      )}
      <p className="muted tiny">Holes lock for players {state.lock_minutes} minutes after the round moves on.</p>
    </section>
  )
}

function AddPlayer({ onAdded, run }) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    if (!name.trim()) return
    setBusy(true)
    const p = await run(() => api('POST', '/admin/players', { name }))
    setBusy(false)
    if (p) {
      setName('')
      onAdded(p)
    }
  }
  return (
    <section className="card">
      <h3>Add a player</h3>
      <form className="row" onSubmit={submit}>
        <input
          className="grow"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Their name"
          maxLength={40}
          autoCapitalize="words"
          autoComplete="off"
        />
        <button className="btn gold" disabled={busy || !name.trim()}>
          Add
        </button>
      </form>
    </section>
  )
}

function PlayerMenu({ player, run, reload, showQr }) {
  const rename = () => {
    const name = prompt(`New name for ${player.name}:`, player.name)
    if (name && name.trim() !== player.name) run(() => api('PATCH', `/admin/players/${player.id}`, { name }).then(reload))
  }
  const reset = () =>
    confirm(`Give ${player.name} a new link? Their old link signs out.`) &&
    run(() =>
      api('POST', `/admin/players/${player.id}/reset-link`).then((r) => {
        reload()
        showQr({ title: player.name, link: r.link, note: `Scan to play as ${player.name}` })
      }),
    )
  return (
    <details className="menu">
      <summary className="btn small ghost">⋯</summary>
      <div className="menu-items">
        <button className="btn small" onClick={rename}>Rename</button>
        <button className="btn small" onClick={reset}>New link</button>
      </div>
    </details>
  )
}

function ScoreEditor({ state, playerId, now, act, schedule }) {
  const cur = state.event.current_hole
  const [hole, setHole] = useState(Math.max(cur, 1))
  if (cur === 0) return <p className="muted small">The round hasn't started.</p>
  return (
    <div className="editor">
      <div className="chips">
        {Array.from({ length: cur }, (_, i) => i + 1).map((h) => (
          <button key={h} className={`chip-btn ${h === hole ? 'active' : ''}`} onClick={() => setHole(h)}>
            {h}
          </button>
        ))}
      </div>
      <ScorePad state={state} playerId={playerId} hole={hole} now={now} act={act} admin barName={schedule.holes[hole - 1].name} />
    </div>
  )
}

function QrModal({ title, link, note, shared, onClose }) {
  const [copied, setCopied] = useState(false)
  const share = async () => {
    if (navigator.share) {
      try {
        await navigator.share({ title: `Bar Golf: ${title}`, url: link })
      } catch {
        /* dismissed */
      }
    } else {
      await navigator.clipboard.writeText(link)
      setCopied(true)
    }
  }
  return createPortal(
    <div className="modal" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="modal-body" onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        <p className="muted">{note}</p>
        <div className="qr">
          <QRCodeSVG value={link} size={260} level="M" marginSize={2} />
        </div>
        <div className="row center-row">
          <button className="btn gold" onClick={share}>
            {navigator.share ? 'Share link' : copied ? 'Copied!' : 'Copy link'}
          </button>
          <button className="btn ghost" onClick={onClose}>
            Done
          </button>
        </div>
        <p className="muted tiny">
          {shared
            ? 'Fine to post anywhere. It can only watch.'
            : "This link signs them in as themselves. Don't post it in the group chat."}
        </p>
      </div>
    </div>,
    document.body,
  )
}
