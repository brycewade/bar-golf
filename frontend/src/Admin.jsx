import { QRCodeSVG } from 'qrcode.react'
import { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import MapLink from './MapLink.jsx'
import ScorePad from './ScorePad.jsx'
import { api, fmtAgo, fmtDistance, fmtTime } from './lib.js'

const ROSTER_REFRESH_MS = 15000
const STALE_MS = 20 * 60000

// Built for admins who are several holes in: big buttons, confirmations, an undo.
export default function Admin({ state, schedule, now, act }) {
  const [roster, setRoster] = useState(null)
  const [qr, setQr] = useState(null) // {title, link, note}
  const [msg, setMsg] = useState(null)
  const [editing, setEditing] = useState(null) // player id
  const [finding, setFinding] = useState(null) // player id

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
      <SwapBar state={state} schedule={schedule} act={act} run={run} />
      <GroupMessage state={state} schedule={schedule} act={act} run={run} />
      <AddPlayer
        onAdded={(p) => {
          loadRoster()
          setQr({ title: p.name, link: p.link, note: `Scan to play as ${p.name}` })
        }}
        run={run}
      />

      <JoinRequests
        waiting={roster?.players.filter((p) => p.pending) || []}
        watchers={roster?.watch_requests || []}
        act={act}
        run={run}
        reload={loadRoster}
      />

      <section className="card">
        <h3>Players</h3>
        {!roster && <p className="muted">Loading…</p>}
        <ul className="roster">
          {roster?.players.filter((p) => !p.pending).map((p) => (
            <li key={p.id}>
              <div className="row between">
                <span className="name">
                  {p.name} {p.is_admin && <span className="chip gold">Course Official</span>}
                </span>
                <span className="row">
                  <button className="btn small" onClick={() => setQr({ title: p.name, link: p.link, note: `Scan to play as ${p.name}` })}>
                    QR
                  </button>
                  <button className="btn small" onClick={() => setEditing(editing === p.id ? null : p.id)}>
                    Scores
                  </button>
                  <PlayerMenu
                    player={p}
                    isMe={p.id === state.me.id}
                    act={act}
                    run={run}
                    reload={loadRoster}
                    showQr={setQr}
                    find={() => setFinding(p.id)}
                  />
                </span>
              </div>
              {finding === p.id && (
                <FindPanel playerId={p.id} now={now} tz={schedule.timeZone} onClose={() => setFinding(null)} />
              )}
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

// "Did we lose Aiden?" Only fetched when an admin opens it on purpose; the server tells the
// player who looked them up.
function FindPanel({ playerId, now, tz, onClose }) {
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState(null)
  const load = useCallback(
    () => api('POST', `/admin/players/${playerId}/find`).then(setInfo, (e) => setErr(e.message)),
    [playerId],
  )
  useEffect(() => {
    load()
  }, [load])

  if (err) return <div className="banner error">{err}</div>
  if (!info) return <p className="muted small">Looking…</p>
  const seen = info.last_seen
  const stale = seen && now - new Date(seen) > STALE_MS
  const loc = info.location
  return (
    <div className="find">
      <div className="find-title">🐈 Finding {info.name}</div>
      <div className={stale ? 'stale' : ''}>
        {seen
          ? `App last open ${fmtAgo(seen, now)} (${fmtTime(new Date(seen), tz)})`
          : "Hasn't opened the app yet."}
      </div>
      {loc ? (
        <>
          <div>
            📍 Last spot: <strong>{fmtDistance(loc.dist_m)} from {loc.near_name}</strong> at{' '}
            {fmtTime(new Date(loc.at), tz)}
          </div>
          <MapLink
            className="btn gold block"
            place={{ latitude: loc.lat, longitude: loc.lon, name: `${info.name}'s last spot` }}
          >
            Open {info.name}'s last spot in Maps
          </MapLink>
        </>
      ) : (
        <div className="muted small">
          {info.share_location
            ? 'Sharing is on, but no spot near the course yet.'
            : `${info.name} hasn't turned on "Find me if I get lost". Try a group message.`}
        </div>
      )}
      <div className="row">
        <button className="btn small" onClick={load}>
          Refresh
        </button>
        <button className="btn ghost small" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="notice tiny">🔔 {info.name} has been notified that you checked on them.</div>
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

// "Wilder is closed!" Swap in a backup bar (or anywhere, by address) and/or move a hole's start
// time. The server posts a group message about it.
function SwapBar({ state, schedule, act, run }) {
  const cur = state.event.current_hole
  const [hole, setHole] = useState(() => Math.min(Math.max(cur + 1, 1), 18))
  const h = schedule.holes[hole - 1]
  const [choice, setChoice] = useState('') // '' = keep this bar, a backup's name, or CUSTOM
  const [query, setQuery] = useState('')
  const [found, setFound] = useState(null)
  const [time, setTime] = useState(h.startTimeLocal)
  const tz = schedule.timeZone

  const pick = (n) => {
    setHole(n)
    setChoice('')
    setFound(null)
    setTime(schedule.holes[n - 1].startTimeLocal)
  }
  const onCourse = new Set(schedule.holes.map((x) => x.name))
  const alts = (schedule.alternates || []).filter((a) => !onCourse.has(a.name))

  const body = {}
  let newName = null
  if (choice === CUSTOM && found) {
    const { name, address, latitude, longitude } = found
    Object.assign(body, { name, address, latitude, longitude })
    newName = name
  } else if (choice && choice !== CUSTOM) {
    body.alternate = choice
    newName = choice
  }
  if (!schedule.test && time && time !== h.startTimeLocal) body.startTimeLocal = time
  const ready = Object.keys(body).length > 0

  const lookup = async () => {
    setFound(null)
    const f = await run(() => api('POST', '/admin/lookup', { query }))
    if (f) setFound(f)
  }
  const submit = async () => {
    const what = [newName && `${h.name} → ${newName}`, body.startTimeLocal && `start at ${clock(body.startTimeLocal)}`]
    if (!confirm(`Hole ${hole}: ${what.filter(Boolean).join(', ')}?\n\nEveryone gets a message about it.`)) return
    const ok = await run(() => act('POST', `/admin/holes/${hole}/swap`, body))
    if (ok) {
      setChoice('')
      setQuery('')
      setFound(null)
    }
  }
  const undo = () =>
    confirm(`Put hole ${hole} back to ${h.swapped_from || h.name} at its planned time? Everyone gets a message.`) &&
    run(() => act('DELETE', `/admin/holes/${hole}/swap`)).then((ok) => ok && pick(hole))

  return (
    <section className="card swap">
      <h3>Swap a bar</h3>
      <p className="muted tiny">Closed, packed, or running late? Change a hole's bar or start time.</p>
      <label htmlFor="swap-hole">Hole</label>
      <select id="swap-hole" value={hole} onChange={(e) => pick(Number(e.target.value))}>
        {schedule.holes.map((x) => (
          <option key={x.hole} value={x.hole}>
            {x.hole} · {fmtTime(x.start, tz)} · {x.name}
          </option>
        ))}
      </select>
      {h.swapped_by && (
        <div className="row between small">
          <span className="muted">
            Changed by {h.swapped_by}
            {h.swapped_from ? ` (planned: ${h.swapped_from})` : ''}
          </span>
          <button className="btn ghost small" onClick={undo}>
            ↩️ Undo
          </button>
        </div>
      )}

      <label htmlFor="swap-bar">New bar</label>
      <select id="swap-bar" value={choice} onChange={(e) => setChoice(e.target.value)}>
        <option value="">Keep {h.name}</option>
        {alts.map((a) => (
          <option key={a.name} value={a.name}>
            {a.name} · {a.note}
          </option>
        ))}
        <option value={CUSTOM}>Somewhere else…</option>
      </select>
      {choice && choice !== CUSTOM && (
        <p className="small muted">📍 {alts.find((a) => a.name === choice)?.address}</p>
      )}
      {choice === CUSTOM && (
        <>
          <div className="row">
            <input
              className="grow"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setFound(null)
              }}
              onKeyDown={(e) => e.key === 'Enter' && query.trim() && lookup()}
              placeholder="Bar name"
              maxLength={160}
            />
            <button className="btn" disabled={!query.trim()} onClick={lookup}>
              Look up
            </button>
          </div>
          {found && (
            <p className="found small">
              <MapLink place={found}>
                📍 <strong>{found.name}</strong>, {found.address}
              </MapLink>{' '}
              <span className="muted">
                ({fmtDistance(found.near.dist_m)} from {found.near.name})
              </span>
            </p>
          )}
        </>
      )}

      {!schedule.test && (
        <>
          <label htmlFor="swap-time">Start time</label>
          <input id="swap-time" type="time" value={time} onChange={(e) => setTime(e.target.value)} />
        </>
      )}
      <button className="btn gold block" disabled={!ready} onClick={submit}>
        Swap and tell everyone
      </button>
    </section>
  )
}

const CUSTOM = '__custom'

function clock(hhmm) {
  const [hh, mm] = hhmm.split(':').map(Number)
  return `${((hh + 11) % 12) + 1}:${String(mm).padStart(2, '0')} ${hh < 12 ? 'AM' : 'PM'}`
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

// People who asked from the app to play or to watch. Denying a player removes them, same as
// Remove player.
function JoinRequests({ waiting, watchers, act, run, reload }) {
  if (!waiting.length && !watchers.length) return null
  const requests = [
    ...waiting.map((p) => ({ ...p, path: `/admin/players/${p.id}`, what: 'to play' })),
    ...watchers.map((w) => ({ ...w, path: `/admin/watchers/${w.id}`, what: 'to follow the scores' })),
  ]
  const approve = (p) => run(() => act('POST', `${p.path}/approve`).then(reload))
  const deny = (p) =>
    confirm(`Deny ${p.name}? Their request is deleted.`) && run(() => act('DELETE', p.path).then(reload))
  return (
    <section className="card">
      <h3>Asking to join</h3>
      <ul className="roster">
        {requests.map((p) => (
          <li key={p.id} className="row between">
            <span className="name">
              {p.name} <span className="muted small">{p.what}</span>
            </span>
            <span className="row">
              <button className="btn gold small" onClick={() => approve(p)}>
                Let in
              </button>
              <button className="btn ghost small" onClick={() => deny(p)}>
                Deny
              </button>
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}

function PlayerMenu({ player, isMe, act, run, reload, showQr, find }) {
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
  const setAdmin = (flag) =>
    confirm(
      flag
        ? `Make ${player.name} a course official? They can run the round, fix scores, swap bars, message everyone and check on people.`
        : `Remove ${player.name} as a course official?`,
    ) && run(() => api('POST', `/admin/players/${player.id}/admin`, { is_admin: flag }).then(reload))
  const remove = () =>
    confirm(`Remove ${player.name}? Their scores and sign-in link are deleted. This can't be undone.`) &&
    run(() => act('DELETE', `/admin/players/${player.id}`).then(reload))
  return (
    <details className="menu">
      <summary className="btn small ghost">⋯</summary>
      <div className="menu-items">
        <button
          className="btn small"
          onClick={(e) => {
            e.currentTarget.closest('details').open = false
            if (confirm(`Check on ${player.name}?\n\n${player.name} will see a note that you checked on them.`)) find()
          }}
        >
          🐈 Find {player.name} <span className="muted tiny">(they'll be notified)</span>
        </button>
        <button className="btn small" onClick={rename}>Rename</button>
        <button className="btn small" onClick={reset}>New link</button>
        {!player.is_admin && (
          <button className="btn small" onClick={() => setAdmin(true)}>
            🔑 Make course official
          </button>
        )}
        {player.is_admin && !isMe && (
          <button className="btn small" onClick={() => setAdmin(false)}>
            Remove as course official
          </button>
        )}
        {!isMe && (
          <button className="btn small danger" onClick={remove}>
            Remove {player.name}
          </button>
        )}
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
