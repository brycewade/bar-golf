import { useEffect, useState } from 'react'
import MapLink from './MapLink.jsx'
import ScorePad from './ScorePad.jsx'
import {
  distanceMeters,
  GEOFENCE_M,
  nearestBar,
  fmtDistance,
  fmtDuration,
  fmtTime,
  getMapsPref,
  isAndroid,
  isIOS,
  setMapsPref,
  walkMinutes,
} from './lib.js'

const NEARBY_M = 60

export default function Now({ state, schedule, me, now, act, geo, gpsOn, toggleGps, toggleSharing }) {
  const { event } = state
  const tz = schedule.timeZone
  const current = event.current_hole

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

      <LocationCard
        gpsOn={gpsOn}
        toggleGps={toggleGps}
        sharing={!!me?.share_location}
        toggleSharing={me ? toggleSharing : null}
        geo={geo}
        schedule={schedule}
        next={current >= 1 ? next : hole}
      />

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
      <MapLink className="address" place={hole}>
        📍 {hole.address}
      </MapLink>
      <div className="countdown ok">
        {ms >= 60000 ? (
          <>
            Tee off in <strong>{fmtDuration(ms)}</strong>
          </>
        ) : (
          <>Waiting for an admin to start the round</>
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

      {next && (
        <MapLink className="btn gold block" place={next} directions>
          🚶 Directions to {next.name}
        </MapLink>
      )}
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

function LocationCard({ gpsOn, toggleGps, sharing, toggleSharing, geo, schedule, next }) {
  const watching = gpsOn || sharing
  let status = null
  if (watching && geo.pos) {
    const nearest = nearestBar(geo.pos, schedule.holes)
    const toNext = next && distanceMeters(geo.pos, next)
    status = (
      <>
        {nearest.d <= NEARBY_M && (
          <div>
            You're at <strong>{nearest.h.name}</strong>.
          </div>
        )}
        {gpsOn && next && toNext > NEARBY_M && (
          <div>
            {fmtDistance(toNext)} to {next.name} · about {walkMinutes(toNext)} min walk{' '}
            <MapLink place={next} directions>
              Directions
            </MapLink>
          </div>
        )}
        {sharing && nearest.d > GEOFENCE_M && (
          <div className="muted">You're outside the course area, so nothing is being shared.</div>
        )}
      </>
    )
  }
  return (
    <section className="card slim">
      <div className="row between">
        <div className="small grow">
          <strong>📍 Walk times from my location</strong>
          <div className="muted tiny">Uses GPS for walk times from where you are.</div>
        </div>
        <Switch on={gpsOn} onClick={toggleGps} label="Walk times from my location" />
      </div>
      {toggleSharing && (
        <div className="row between share-row">
          <div className="small grow">
            <strong>🐈 Find me if I get lost</strong>
            <div className="muted tiny">
              Herding cats is hard. {sharing ? 'Admins can see' : 'Let the admins see'} where you last had the
              app open.{' '}
              Only within ½ mile of a course bar, only your latest spot, deleted after the event. If an admin checks on you, you'll get a note saying who.
            </div>
          </div>
          <Switch on={sharing} onClick={toggleSharing} label="Find me if I get lost" />
        </div>
      )}
      <MapsChoice />
      {watching && (
        <div className="small geo-status">
          {geo.error && <span className="muted">{geo.error}</span>}
          {!geo.pos && !geo.error && <span className="muted">Finding you…</span>}
          {status}
        </div>
      )}
    </section>
  )
}

// Phones get their own map app by default; offer Google Maps instead. Computers just use Google.
function MapsChoice() {
  const [pref, setPref] = useState(getMapsPref)
  if (!isIOS && !isAndroid) return null
  const choose = (v) => {
    setMapsPref(v)
    setPref(v)
  }
  const mine = isIOS ? ['apple', 'Apple Maps'] : ['device', "Phone's map app"]
  return (
    <div className="row between share-row">
      <div className="small grow">
        <strong>🗺️ Open maps in</strong>
      </div>
      <div className="segmented" role="radiogroup" aria-label="Map app">
        {[mine, ['google', 'Google Maps']].map(([v, label]) => (
          <button key={v} role="radio" aria-checked={pref === v} className={pref === v ? 'active' : ''} onClick={() => choose(v)}>
            {label}
          </button>
        ))}
      </div>
    </div>
  )
}

// An on/off switch that shows its state, not an action, so "on" can't be misread.
function Switch({ on, onClick, label }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} className="switch-wrap" onClick={onClick}>
      <span className={`switch ${on ? 'on' : ''}`}>
        <span className="knob" />
      </span>
      <span className={`switch-text ${on ? 'on' : ''}`}>{on ? 'On' : 'Off'}</span>
    </button>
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
      <p className="muted tiny">Tap a bar to open it in your map app.</p>
      <ol className="schedule">
        {schedule.holes.map((h) => {
          const cls = finished || h.hole < current ? 'done' : h.hole === current ? 'current' : ''
          return (
            <li key={h.hole} className={cls}>
              <span className="num">{h.hole}</span>
              <span className="grow">
                <MapLink className="bar-link" place={h}>
                  {h.name}
                </MapLink>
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
