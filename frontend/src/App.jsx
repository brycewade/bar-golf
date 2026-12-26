import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Admin from './Admin.jsx'
import Board from './Board.jsx'
import Now from './Now.jsx'
import Rules from './Rules.jsx'
import { api, ApiError, buildSchedule, clearToken, getToken } from './lib.js'

const POLL_MS = 10000

export default function App() {
  const [state, setState] = useState(null)
  const [error, setError] = useState(null)
  const [signedOut, setSignedOut] = useState(!getToken())
  const [tab, setTab] = useState('now')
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

  const schedule = useMemo(() => state && buildSchedule(state.schedule), [state?.schedule])
  const now = useNow(skew)

  if (signedOut) return <SignedOut />
  if (!state) return <Shell><p className="muted center pad">{error || 'Loading…'}</p></Shell>

  const me = state.me
  const tabs = [
    ['now', 'Now', '⛳'],
    ['board', 'Board', '🏆'],
    ['rules', 'Rules', '📜'],
    ...(me?.is_admin ? [['admin', 'Admin', '🔑']] : []),
  ]
  const ctx = { state, schedule, me, now, act }

  return (
    <Shell me={me}>
      {error && <div className="banner error">{error}</div>}
      <main className="content">
        {tab === 'now' && <Now {...ctx} />}
        {tab === 'board' && <Board {...ctx} />}
        {tab === 'rules' && <Rules />}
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
        {me && <div className="whoami">{me.name}{me.is_admin && <span className="chip gold">Admin</span>}</div>}
      </header>
      {children}
    </div>
  )
}

function SignedOut() {
  const [showRules, setShowRules] = useState(false)
  return (
    <Shell>
      <main className="content">
        <section className="card center">
          <div className="big-emoji">❄️⛳🍺</div>
          <h2>Welcome to the course</h2>
          <p>Scan the QR code from one of the admins to sign in as yourself.</p>
          <p className="muted">If your link stopped working, an admin can give you a new one.</p>
          <button className="btn ghost" onClick={() => setShowRules(!showRules)}>
            {showRules ? 'Hide the rules' : 'Read the rules'}
          </button>
        </section>
        {showRules && <Rules />}
      </main>
    </Shell>
  )
}
