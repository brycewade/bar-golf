import { useState } from 'react'
import { fmtDistance, GEOFENCE_M, getMapsPref, isAndroid, isIOS, nearestBar, setMapsPref } from './lib.js'

const NEARBY_M = 60

export default function Settings({ me, schedule, geo, gpsOn, toggleGps, toggleSharing, logout, welcome, goNow }) {
  return (
    <>
      {welcome && me && (
        <section className="card hole-card center">
          <div className="big-emoji">❄️⛳🍺</div>
          <h2>Welcome, {me.name}!</h2>
          <p>Walk times and Find me start on. Change anything below, then tap Done. You can come back to this tab anytime.</p>
        </section>
      )}
      <LocationSettings
        gpsOn={gpsOn}
        toggleGps={toggleGps}
        sharing={!!me?.share_location}
        toggleSharing={me ? toggleSharing : null}
        geo={geo}
        schedule={schedule}
      />
      <section className="card">
        <h3>Maps</h3>
        <MapsChoice />
      </section>
      {welcome && (
        <button className="btn gold block big" onClick={goNow}>
          ⛳ Done, go to Now
        </button>
      )}
      {me && (
        <section className="card">
          <h3>You</h3>
          <p>
            Signed in as <strong>{me.name}</strong>.
          </p>
          <p className="muted small">Lost your link or switching phones? Ask a course official for a new QR code.</p>
          <button className="btn ghost block" onClick={logout}>
            Done golfing? Log out
          </button>
        </section>
      )}
    </>
  )
}

function LocationSettings({ gpsOn, toggleGps, sharing, toggleSharing, geo, schedule }) {
  const watching = gpsOn || sharing
  let status = null
  if (watching && geo.pos) {
    const nearest = nearestBar(geo.pos, schedule.holes)
    status = (
      <>
        <div>
          {nearest.d <= NEARBY_M ? (
            <>
              ✓ Location found: you're at <strong>{nearest.h.name}</strong>.
            </>
          ) : (
            <>
              ✓ Location found: {fmtDistance(nearest.d)} from {nearest.h.name}.
            </>
          )}
        </div>
        {sharing && nearest.d > GEOFENCE_M && (
          <div className="muted">You're outside the course area, so nothing is being shared.</div>
        )}
      </>
    )
  }
  return (
    <section className="card">
      <h3>Location</h3>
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
              Herding cats is hard. {sharing ? 'Course officials can see' : 'Let the course officials see'} where you last had the
              app open.{' '}
              Only within ½ mile of a course bar, only your latest spot, deleted after the event. If a course official checks on you, you'll get a note saying who.
            </div>
          </div>
          <Switch on={sharing} onClick={toggleSharing} label="Find me if I get lost" />
        </div>
      )}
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
  if (!isIOS && !isAndroid) {
    return <p className="muted small">Maps open in Google Maps on this device.</p>
  }
  const choose = (v) => {
    setMapsPref(v)
    setPref(v)
  }
  const mine = isIOS ? ['apple', 'Apple Maps'] : ['device', "Phone's map app"]
  return (
    <div className="row between">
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

