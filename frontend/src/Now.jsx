import { useEffect, useState } from 'react'
import ScorePad from './ScorePad.jsx'
import {
  distanceMeters,
  fmtDistance,
  fmtDuration,
  fmtTime,
  walkingDirections,
  walkMinutes,
} from './lib.js'

const GEO_KEY = 'bargolf.gps'
const NEARBY_M = 60

export default function Now({ state, schedule, me, now, act }) {
  const { event } = state
  const tz = schedule.timeZone
  const current = event.current_hole
  const [geoOn, setGeoOn] = useState(() => localStorage.getItem(GEO_KEY) === 'on')
  const geo = useGeo(geoOn)

  const toggleGeo = () => {
    localStorage.setItem(GEO_KEY, geoOn ? 'off' : 'on')
    setGeoOn(!geoOn)
  }

  const hole = schedule.holes[Math.max(current, 1) - 1]
  const next = current >= 1 ? schedule.holes[current] : schedule.holes[0]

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

      <LocationCard geoOn={geoOn} toggle={toggleGeo} geo={geo} schedule={schedule} next={current >= 1 ? next : hole} />

      {me && current >= 1 && <MyScore state={state} me={me} now={now} act={act} schedule={schedule} />}

      <ScheduleList schedule={schedule} current={current} finished={!!event.finished_at} tz={tz} />
    </>
  )
}

function TeeTime({ hole, now, tz }) {
  const ms = hole.start - now
  return (
    <section className="card hole-card">
      <div className="eyebrow">Tee time · Hole 1</div>
      <h2>{hole.name}</h2>
      <a className="address" href={walkingDirections(hole)} target="_blank" rel="noreferrer">
        📍 {hole.address}
      </a>
      <div className="countdown ok">
        {ms > 0 ? (
          <>
            Tee off in <strong>{fmtDuration(ms)}</strong>
          </>
        ) : (
          <>Waiting for an admin to start the round</>
        )}
        <div className="muted small">Scheduled {fmtTime(hole.start, tz)}</div>
      </div>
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
      <a className="address" href={walkingDirections(hole)} target="_blank" rel="noreferrer">
        📍 {hole.address}
      </a>

      <div className={`countdown ${level}`}>
        {level === 'late' ? (
          <>
            ⚠️ <strong>Behind by {fmtDuration(ms)}</strong>, {next ? 'time to move!' : 'last call!'}
          </>
        ) : (
          <>
            {next ? 'Leave' : 'Round ends'} in <strong>{fmtDuration(ms)}</strong>
          </>
        )}
        <div className="small">
          {next
            ? `Leave by ${fmtTime(leaveBy, tz)} · ${walk} min walk to ${next.name} (${fmtTime(next.start, tz)})`
            : `Finish by ${fmtTime(hole.end, tz)}`}
        </div>
      </div>

      {lateStart > 5 * 60000 && (
        <div className="muted small">This hole started {fmtDuration(lateStart)} behind schedule.</div>
      )}
      {hole.reminder && <Reminder reminder={hole.reminder} />}
    </section>
  )
}

function Reminder({ reminder }) {
  return (
    <div className="reminder">
      <div>
        🔔 <strong>Reminder:</strong> {reminder.text}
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

function useGeo(enabled) {
  const [geo, setGeo] = useState({ pos: null, error: null })
  useEffect(() => {
    if (!enabled) {
      setGeo({ pos: null, error: null })
      return
    }
    if (!navigator.geolocation) {
      setGeo({ pos: null, error: 'This browser has no location support.' })
      return
    }
    const id = navigator.geolocation.watchPosition(
      (p) => setGeo({ pos: { latitude: p.coords.latitude, longitude: p.coords.longitude }, error: null }),
      (e) => setGeo({ pos: null, error: e.code === 1 ? 'Location permission denied.' : 'Location unavailable.' }),
      { enableHighAccuracy: true, maximumAge: 30000, timeout: 30000 },
    )
    return () => navigator.geolocation.clearWatch(id)
  }, [enabled])
  return geo
}

function LocationCard({ geoOn, toggle, geo, schedule, next }) {
  let status = null
  if (geoOn && geo.pos) {
    const nearest = schedule.holes
      .map((h) => ({ h, d: distanceMeters(geo.pos, h) }))
      .sort((a, b) => a.d - b.d)[0]
    const toNext = next && distanceMeters(geo.pos, next)
    status = (
      <>
        {nearest.d <= NEARBY_M && <div>You're at <strong>{nearest.h.name}</strong>.</div>}
        {next && toNext > NEARBY_M && (
          <div>
            {fmtDistance(toNext)} to {next.name} · about {walkMinutes(toNext)} min walk{' '}
            <a href={walkingDirections(next)} target="_blank" rel="noreferrer">
              Directions
            </a>
          </div>
        )}
      </>
    )
  }
  return (
    <section className="card slim row between">
      <div className="small">
        {!geoOn && <span className="muted">Turn on location for walk times from where you are.</span>}
        {geoOn && geo.error && <span className="muted">{geo.error}</span>}
        {geoOn && !geo.pos && !geo.error && <span className="muted">Finding you…</span>}
        {status}
        {geoOn && <div className="muted tiny">Your location stays on your phone.</div>}
      </div>
      <button className="btn ghost small" onClick={toggle}>
        {geoOn ? 'GPS off' : '📍 GPS on'}
      </button>
    </section>
  )
}

function MyScore({ state, me, now, act, schedule }) {
  const current = state.event.current_hole
  const [hole, setHole] = useState(current)
  useEffect(() => setHole(current), [current])
  const locks = state.event.locks

  return (
    <section className="card">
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

function ScheduleList({ schedule, current, finished, tz }) {
  return (
    <section className="card">
      <h3>The course</h3>
      <ol className="schedule">
        {schedule.holes.map((h) => {
          const cls = finished || h.hole < current ? 'done' : h.hole === current ? 'current' : ''
          return (
            <li key={h.hole} className={cls}>
              <span className="num">{h.hole}</span>
              <span className="grow">
                {h.name}
                {h.mealDurationMinutes ? ' 🍽️' : ''}
                {h.reminder ? ' 🔔' : ''}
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
