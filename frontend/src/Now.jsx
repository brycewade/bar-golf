import { useEffect, useState } from 'react'
import MapLink from './MapLink.jsx'
import ScorePad from './ScorePad.jsx'
import { distanceMeters, fmtDistance, fmtDuration, fmtTime, walkMinutes } from './lib.js'

const NEARBY_M = 60

export default function Now({ state, schedule, me, now, act, geo }) {
  const { event } = state
  const tz = schedule.timeZone
  const current = event.current_hole

  const hole = schedule.holes[Math.max(current, 1) - 1]
  const next = current >= 1 ? schedule.holes[current] : schedule.holes[0]
  const scoring = !!me && current >= 1 && !event.finished_at

  return (
    <>
      {event.finished_at ? (
        <section className="card center">
          <div className="big-emoji">🏆🎄</div>
          <h2>Round complete!</h2>
          <p>Check the Board for final results. Get home safe.</p>
        </section>
      ) : current === 0 ? (
        <TeeTime hole={hole} now={now} tz={tz} />
      ) : (
        <CurrentHole
          hole={hole}
          next={next}
          started={event.started[current]}
          now={now}
          tz={tz}
          pos={geo.pos}
        />
      )}

      {scoring && <MyScore state={state} me={me} now={now} act={act} schedule={schedule} />}

      {current >= 1 && !event.finished_at && hole.reminder && <Reminder reminder={hole.reminder} />}

      <ScheduleList schedule={schedule} current={current} finished={!!event.finished_at} tz={tz} scoring={scoring} />
    </>
  )
}

function TeeTime({ hole, now, tz }) {
  const ms = hole.start - now
  return (
    <section className="card hole-card">
      <div className="eyebrow">Tee time · Hole 1</div>
      <h2>{hole.name}</h2>
      <MapLink className="address" place={hole}>
        📍 {hole.address}
      </MapLink>
      <div className="countdown ok">
        {ms >= 60000 ? (
          <>
            Tee off in <strong>{fmtDuration(ms)}</strong>
          </>
        ) : (
          <>Waiting for a course official to start the round</>
        )}
        <div className="muted small">Scheduled {fmtTime(hole.start, tz)}</div>
      </div>
      <MapLink className="btn gold block" place={hole} directions>
        🚶 Directions to {hole.name}
      </MapLink>
    </section>
  )
}

function CurrentHole({ hole, next, started, now, tz, pos }) {
  // Walk time to the next bar: from where you are if GPS is on, else from this bar.
  const from = pos || hole
  const walk = next ? walkMinutes(distanceMeters(from, next)) : 0
  const leaveBy = new Date(hole.end.getTime() - walk * 60000)
  const ms = leaveBy - now
  const level = ms < 0 ? 'late' : ms <= 5 * 60000 ? 'danger' : ms <= 10 * 60000 ? 'warn' : 'ok'
  const lateStart = started ? new Date(started) - hole.start : 0

  return (
    <section className="card hole-card">
      <div className="eyebrow">
        Hole {hole.hole} of 18 {hole.mealDurationMinutes ? '· 🍽️ Meal stop' : ''}
      </div>
      <h2>{hole.name}</h2>
      <MapLink className="address" place={hole}>
        📍 {hole.address}
      </MapLink>

      <div className={`countdown ${level}`}>
        {level === 'late' ? (
          <>
            {next ? (
              <>
                ⚠️ <strong>You should have left by now!</strong>
                <div className="small">
                  Next up: {next.name} at {fmtTime(next.start, tz)}
                </div>
              </>
            ) : (
              <>
                ⏰ <strong>Scoring closes now!</strong>
                <div className="small">Get your hole 18 score in. No need to leave.</div>
              </>
            )}
          </>
        ) : (
          <>
            {next ? 'Leave' : 'Scoring closes'} in <strong>{fmtDuration(ms)}</strong>
            <div className="small">
              {next
                ? `Leave by ${fmtTime(leaveBy, tz)} · ${walk} min walk to ${next.name} (${fmtTime(next.start, tz)})`
                : `Record your hole 18 score by ${fmtTime(hole.end, tz)}. No need to leave!`}
            </div>
          </>
        )}
      </div>

      {pos && next && <WhereAmI pos={pos} next={next} />}
      {next && (
        <MapLink className="btn gold block" place={next} directions>
          🚶 Directions to {next.name}
        </MapLink>
      )}
      {lateStart > 5 * 60000 && (
        <div className="muted small">This hole started {fmtDuration(lateStart)} behind schedule.</div>
      )}
    </section>
  )
}

function WhereAmI({ pos, next }) {
  const d = distanceMeters(pos, next)
  return (
    <div className="small where-am-i">
      📍 {d <= NEARBY_M ? `You're at ${next.name}.` : `${fmtDistance(d)} from ${next.name}`}
    </div>
  )
}

// Reminder text can link a word, markdown style: "Call your [mommy](https://...)?"
function withLinks(text) {
  return text.split(/(\[[^\]]+\]\([^)\s]+\))/).map((part, i) => {
    const m = part.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/)
    return m ? (
      <a key={i} href={m[2]} target="_blank" rel="noreferrer">
        {m[1]}
      </a>
    ) : (
      part
    )
  })
}

function Reminder({ reminder }) {
  return (
    <div className="reminder card">
      <div>
        🔔 <strong>Reminder:</strong> {withLinks(reminder.text)}
      </div>
      <div className="row wrap">
        {reminder.links.map((l) => (
          <a key={l.href} className="btn gold small" href={l.href} target="_blank" rel="noreferrer">
            {l.label}
          </a>
        ))}
      </div>
    </div>
  )
}

function MyScore({ state, me, now, act, schedule }) {
  const current = state.event.current_hole
  const [hole, setHole] = useState(current)
  useEffect(() => setHole(current), [current])
  const locks = state.event.locks

  return (
    <section className="card" id="my-score">
      <div className="row between">
        <h3>My score · Hole {hole}</h3>
      </div>
      {current > 1 && (
        <div className="chips">
          {Array.from({ length: current }, (_, i) => i + 1).map((h) => {
            const locked = locks[h] && now >= new Date(locks[h])
            return (
              <button key={h} className={`chip-btn ${h === hole ? 'active' : ''}`} onClick={() => setHole(h)}>
                {locked ? '🔒' : ''}
                {h}
              </button>
            )
          })}
        </div>
      )}
      <ScorePad state={state} playerId={me.id} hole={hole} now={now} act={act} admin={false} barName={schedule.holes[hole - 1].name} />
    </section>
  )
}

// The 🍽️ and 🔔 in the course list: tap one to see what it means.
function Tip({ icon, label, text }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      {' '}
      <button className="bell" aria-label={`Show ${label}`} aria-expanded={open} onClick={() => setOpen(!open)}>
        {icon}
      </button>
      {open && <span className="was muted">{withLinks(text)}</span>}
    </>
  )
}

function ScheduleList({ schedule, current, finished, tz, scoring }) {
  const toScore = (e) => {
    e.preventDefault()
    document.getElementById('my-score')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  return (
    <section className="card">
      <h3>The course</h3>
      <p className="muted tiny">
        Tap a bar to open it in your map app{scoring ? ', or the current one to check in' : ''}.
      </p>
      <ol className="schedule">
        {schedule.holes.map((h) => {
          const cls = finished || h.hole < current ? 'done' : h.hole === current ? 'current' : ''
          return (
            <li key={h.hole} className={cls}>
              <span className="num">{h.hole}</span>
              <span className="grow">
                {scoring && h.hole === current ? (
                  // The hole being played: jump up to check in / score instead of the map.
                  <a className="bar-link" href="#my-score" onClick={toScore}>
                    {h.name} ⛳
                  </a>
                ) : (
                  <MapLink className="bar-link" place={h}>
                    {h.name}
                  </MapLink>
                )}
                {h.mealDurationMinutes ? (
                  <Tip icon="🍽️" label="meal stop" text={`Meal stop: about ${h.mealDurationMinutes} minutes to eat.`} />
                ) : null}
                {h.reminder && <Tip icon="🔔" label="reminder" text={h.reminder.text} />}
                {h.swapped_from && <span className="was muted">instead of {h.swapped_from}</span>}
              </span>
              <span className="muted">{fmtTime(h.start, tz)}</span>
            </li>
          )
        })}
        <li className={finished ? 'done' : ''}>
          <span className="num">🏁</span>
          <span className="grow">Finish</span>
          <span className="muted">{fmtTime(schedule.finish, tz)}</span>
        </li>
      </ol>
    </section>
  )
}
