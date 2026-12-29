import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Admin from './Admin.jsx'
import Board from './Board.jsx'
import Now from './Now.jsx'
import Rules from './Rules.jsx'
import Settings from './Settings.jsx'
import {
  api,
  ApiError,
  buildSchedule,
  clearToken,
  distanceMeters,
  fmtTime,
  GEOFENCE_M,
  getToken,
  nearestBar,
  setToken,
} from './lib.js'

const POLL_MS = 10000
const GPS_KEY = 'bargolf.gps'
const DISMISSED_KEY = 'bargolf.dismissed'
const FINDME_KEY = 'bargolf.findme' // set once this phone has flipped Find me itself
const REPORT_EVERY_MS = 60000
const REPORT_MOVED_M = 50

export default function App({ signedInVia }) {
  const [state, setState] = useState(null)
  const [error, setError] = useState(null)
  const [signedOut, setSignedOut] = useState(!getToken())
  // A fresh sign-in from a player's QR code lands on Settings to set up location and maps.
  const [tab, setTab] = useState(signedInVia === 'join' ? 'settings' : 'now')
  const [welcome, setWelcome] = useState(signedInVia === 'join')
  const skew = useRef(0) // server clock minus phone clock

  const accept = useCallback((data) => {
    skew.current = new Date(data.now).getTime() - Date.now()
    setState(data)
    setError(null)
  }, [])

  const fail = useCallback((e) => {
    if (e instanceof ApiError && e.status === 401) {
      clearToken()
      setSignedOut(true)
    } else {
      setError(e.message)
    }
  }, [])

  const refresh = useCallback(() => api('GET', '/state').then(accept, fail), [accept, fail])

  // Poll while the page is visible; refresh as soon as it comes back to the foreground.
  useEffect(() => {
    if (signedOut) return
    refresh()
    const id = setInterval(() => document.visibilityState === 'visible' && refresh(), POLL_MS)
    const onVis = () => document.visibilityState === 'visible' && refresh()
    document.addEventListener('visibilitychange', onVis)
    return () => {
      clearInterval(id)
      document.removeEventListener('visibilitychange', onVis)
    }
  }, [signedOut, refresh])

  // Mutations return the full new state.
  const act = useCallback(
    (method, path, body) =>
      api(method, path, body).then(
        (data) => {
          if (data.players) accept(data)
          else refresh()
          return data
        },
        (e) => {
          fail(e)
          throw e
        },
      ),
    [accept, fail, refresh],
  )

  const startedAt = state?.event?.started[1]
  const schedule = useMemo(
    () => state?.schedule && buildSchedule(state.schedule, startedAt),
    [state?.schedule, startedAt],
  )
  const now = useNow(skew)

  // One GPS watch for both walk times (local only) and opt-in sharing with admins.
  const [gpsOn, setGpsOn] = useState(() => localStorage.getItem(GPS_KEY) === 'on')
  const sharing = !!state?.me?.share_location
  const geo = useGeo(!signedOut && (gpsOn || sharing))
  useLocationReporter(geo.pos, sharing, schedule)

  const toggleGps = () => {
    localStorage.setItem(GPS_KEY, gpsOn ? 'off' : 'on')
    setGpsOn(!gpsOn)
  }
  const toggleSharing = () => {
    localStorage.setItem(FINDME_KEY, sharing ? 'off' : 'on')
    act('PUT', '/me/sharing', { enabled: !sharing }).catch(() => {})
  }

  // A new player (from a QR code or link, or let in after asking to join) starts with walk
  // times and Find me on, unless this phone already switched them itself.
  const fresh = useRef(signedInVia === 'join')
  const joined = () => (fresh.current = true)
  const ready = !!state?.me && !state.me.pending
  useEffect(() => {
    if (!fresh.current || !ready) return
    fresh.current = false
    if (localStorage.getItem(GPS_KEY) === null) {
      localStorage.setItem(GPS_KEY, 'on')
      setGpsOn(true)
    }
    if (localStorage.getItem(FINDME_KEY) === null && !sharing) {
      act('PUT', '/me/sharing', { enabled: true }).catch(() => {})
    }
  }, [ready, sharing, act])

  // Logging out forgets this phone's link and, if Find me is on, turns it off (which deletes
  // the stored spot), since the app won't be sending any more updates.
  const logout = () => {
    if (!window.confirm("Log out? To sign back in you'll need your QR code or a new link from a course official.")) return
    const off = sharing ? api('PUT', '/me/sharing', { enabled: false }).catch(() => {}) : Promise.resolve()
    off.then(() => {
      clearToken()
      setState(null)
      setSignedOut(true)
    })
  }

  // Once a course official lets a waiting player in, set them up like a fresh QR sign-in.
  const pending = state?.me?.pending
  const wasPending = useRef(pending)
  useEffect(() => {
    if (wasPending.current && pending === false) {
      setTab('settings')
      setWelcome(true)
    }
    wasPending.current = pending
  }, [pending])

  if (signedOut)
    return (
      <SignedOut
        onJoined={() => {
          joined()
          setSignedOut(false)
        }}
        onWatch={() => setSignedOut(false)}
      />
    )
  if (!state) return <Shell><p className="muted center pad">{error || 'Loading…'}</p></Shell>
  if (state.waiting_to_watch) {
    return (
      <Shell>
        <main className="content">
          <Waiting name={state.waiting_to_watch} watching />
        </main>
      </Shell>
    )
  }

  // Someone waiting to be let in sees what a spectator sees.
  const me = state.me?.pending ? null : state.me
  const tabs = [
    ['now', 'Now', '⛳'],
    ['board', 'Board', '🏆'],
    ['rules', 'Rules', '📜'],
    ...(me ? [['settings', 'Settings', '⚙️']] : []),
    ...(me?.is_admin ? [['admin', 'Admin', '🔑']] : []),
  ]
  const ctx = { state, schedule, me, now, act, geo, gpsOn, toggleGps, toggleSharing, logout }

  return (
    <Shell me={state.me}>
      <main className="content">
        {schedule.test && (
          <div className="test-strip">
            🧪 TEST MODE · {schedule.test.minutesPerHole} min per hole · scores get wiped before Dec 30
          </div>
        )}
        {error && <div className="banner error">{error}</div>}
        <Messages messages={state.messages} tz={schedule.timeZone} />
        {me?.looked_up && <LookedUp lookup={me.looked_up} tz={schedule.timeZone} logout={logout} />}
        {state.me?.pending && <Waiting name={state.me.name} />}
        {!state.me && tab === 'now' && (
          <AskToJoin
            onJoined={() => {
              joined()
              refresh()
            }}
            collapsed
          />
        )}
        {tab === 'now' && <Now {...ctx} />}
        {tab === 'board' && <Board {...ctx} />}
        {tab === 'rules' && <Rules />}
        {tab === 'settings' && me && (
          <Settings
            {...ctx}
            welcome={welcome}
            goNow={() => {
              setWelcome(false)
              setTab('now')
            }}
          />
        )}
        {tab === 'admin' && me?.is_admin && <Admin {...ctx} />}
      </main>
      <nav className="tabbar">
        {tabs.map(([id, label, icon]) => (
          <button key={id} className={tab === id ? 'active' : ''} onClick={() => setTab(id)}>
            <span className="tab-icon">{icon}</span>
            {label}
          </button>
        ))}
      </nav>
    </Shell>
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
      (p) =>
        setGeo({
          pos: { latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy: p.coords.accuracy },
          error: null,
        }),
      (e) => setGeo({ pos: null, error: e.code === 1 ? 'Location permission denied.' : 'Location unavailable.' }),
      { enableHighAccuracy: true, maximumAge: 30000, timeout: 30000 },
    )
    return () => navigator.geolocation.clearWatch(id)
  }, [enabled])
  return geo
}

// While sharing is on, send the latest position at most once a minute (sooner if you've
// moved), and only when inside the course area. The server checks the area again.
function useLocationReporter(pos, sharing, schedule) {
  const last = useRef(null)
  useEffect(() => {
    if (!sharing || !pos || !schedule) return
    if (nearestBar(pos, schedule.holes).d > GEOFENCE_M) return
    const l = last.current
    if (l && Date.now() - l.t < REPORT_EVERY_MS && distanceMeters(l.pos, pos) < REPORT_MOVED_M) return
    last.current = { t: Date.now(), pos }
    api('POST', '/location', {
      latitude: pos.latitude,
      longitude: pos.longitude,
      accuracy: pos.accuracy || 0,
    }).catch(() => {})
  }, [pos, sharing, schedule])
  useEffect(() => {
    if (!sharing) last.current = null
  }, [sharing])
}

// Admin announcements: a banner on every tab until dismissed. Buzzes (where the phone
// allows it) when a new one arrives.
function Messages({ messages, tz }) {
  const [dismissed, setDismissed] = useState(
    () => new Set(JSON.parse(localStorage.getItem(DISMISSED_KEY) || '[]')),
  )
  const visible = messages.filter((m) => !dismissed.has(m.id)).slice(0, 3)
  const seen = useRef(null)
  const ids = visible.map((m) => m.id).join('|')
  useEffect(() => {
    const current = ids ? ids.split('|') : []
    if (seen.current && current.some((id) => !seen.current.has(id))) navigator.vibrate?.([200, 100, 200])
    seen.current = new Set([...(seen.current || []), ...current])
  }, [ids])

  const dismiss = (id) => {
    const next = new Set(dismissed).add(id)
    localStorage.setItem(DISMISSED_KEY, JSON.stringify([...next].slice(-50)))
    setDismissed(next)
  }
  return visible.map((m) => (
    <div key={m.id} className="message" role="status">
      <div className="grow">
        <div className="message-meta">
          📣 {m.author} · {fmtTime(new Date(m.created_at), tz)}
        </div>
        <div className="message-text">{m.text}</div>
      </div>
      <button className="btn ghost small" aria-label="Dismiss message" onClick={() => dismiss(m.id)}>
        ✕
      </button>
    </div>
  ))
}

// Transparency for "Find": tell people when an admin checked where they were.
function LookedUp({ lookup, tz, logout }) {
  const key = `bargolf.lookup.${lookup.at}`
  const [hidden, setHidden] = useState(() => localStorage.getItem(key) === 'seen')
  useEffect(() => setHidden(localStorage.getItem(key) === 'seen'), [key])
  if (hidden) return null
  return (
    <div className="message lookup" role="status">
      <div className="grow message-text">
        🐈 <strong>Privacy notice:</strong> {lookup.by} was worried about you and checked on you at{' '}
        {fmtTime(new Date(lookup.at), tz)}.{' '}
        {lookup.result === 'shared' && 'They saw the last spot your phone shared near the course.'}
        {lookup.result === 'out_of_bounds' && (
          <>
            Your location wasn't shared: you're Out of Bounds (your phone hasn't reported a spot within ½
            mile of a course bar).
          </>
        )}
        {lookup.result === 'sharing_off' && (
          <>Your location wasn't shared because Find me is off. They only saw when you last had the app open.</>
        )}
        {(lookup.result === 'out_of_bounds' || lookup.result === 'sharing_off') && (
          <>
            {' '}
            Done golfing?{' '}
            <button className="link-btn" onClick={logout}>
              Log out
            </button>
          </>
        )}
      </div>
      <button
        className="btn ghost small"
        aria-label="Dismiss"
        onClick={() => {
          localStorage.setItem(key, 'seen')
          setHidden(true)
        }}
      >
        ✕
      </button>
    </div>
  )
}

// Ticks every second, corrected for the difference between phone and server clocks.
function useNow(skew) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const id = setInterval(() => setNow(new Date(Date.now() + skew.current)), 1000)
    return () => clearInterval(id)
  }, [skew])
  return now
}

function Shell({ me, children }) {
  return (
    <div className="app">
      <div className="lights" aria-hidden="true" />
      <header className="header">
        <img src="/favicon.svg" alt="" className="logo" />
        <div>
          <h1>Bar Golf</h1>
          <div className="subtitle">Iowa City · Dec 30, 2026</div>
        </div>
        {me && <div className="whoami">{me.name}{me.is_admin && <span className="chip gold">Course Official</span>}</div>}
      </header>
      {children}
    </div>
  )
}

// Anyone can ask; a course official approves them from the Admin tab. The new player's
// token is saved right away, so this phone becomes theirs once they're let in.
// watch: ask for the spectator view instead of to play.
function AskToJoin({ onJoined, collapsed, watch }) {
  const [open, setOpen] = useState(!collapsed)
  const [name, setName] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  if (!open) {
    return (
      <button className="btn ghost block" onClick={() => setOpen(true)}>
        {watch ? '📊 Not playing? Follow the scores' : '⛳ Ready to get teed up? Ask to join'}
      </button>
    )
  }
  const submit = (e) => {
    e.preventDefault()
    setBusy(true)
    setErr(null)
    api('POST', watch ? '/watch' : '/join', { name })
      .then((r) => {
        setToken(r.token)
        onJoined()
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false))
  }
  return (
    <section className="card">
      <h3>{watch ? 'Follow the scores' : 'Ask to join'}</h3>
      <p className="muted small">
        {watch
          ? "Ask for access to the live leaderboard. A course official has to approve it, so tell them who's asking."
          : 'A course official has to let you in. Use the name your group knows you by.'}
      </p>
      <form className="row" onSubmit={submit}>
        <input
          className="grow"
          placeholder="Your name"
          maxLength={40}
          value={name}
          onChange={(e) => setName(e.target.value)}
          aria-label="Your name"
        />
        <button className="btn gold" disabled={busy || !name.trim()}>
          Ask
        </button>
      </form>
      {err && <div className="banner error">{err}</div>}
    </section>
  )
}

function Waiting({ name, watching }) {
  return (
    <section className="card center">
      <div className="big-emoji">{watching ? '📊' : '⏳'}</div>
      <h2>Thanks, {name}!</h2>
      <p>
        {watching
          ? "A course official will approve your request shortly. The leaderboard shows up here as soon as they do; this page updates on its own."
          : 'A course official will let you in shortly. This page updates on its own.'}
      </p>
      {!watching && <p className="muted small">Meanwhile you can follow the leaderboard and read the rules.</p>}
    </section>
  )
}

function SignedOut({ onJoined, onWatch }) {
  const [showRules, setShowRules] = useState(false)
  return (
    <Shell>
      <main className="content">
        <section className="card center">
          <div className="big-emoji">❄️⛳🍺</div>
          <h2>Welcome to the course</h2>
          <p>Scan the QR code from one of the course officials to sign in as yourself.</p>
          <p className="muted">If your link stopped working, a course official can give you a new one.</p>
          <button className="btn ghost" onClick={() => setShowRules(!showRules)}>
            {showRules ? 'Hide the rules' : 'Read the rules'}
          </button>
        </section>
        <AskToJoin onJoined={onJoined} collapsed />
        <AskToJoin onJoined={onWatch} collapsed watch />
        {showRules && <Rules />}
      </main>
    </Shell>
  )
}
