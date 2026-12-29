// API client, schedule math, GPS helpers and formatting. No React here.

const TOKEN_KEY = 'bargolf.token'

export const getToken = () => localStorage.getItem(TOKEN_KEY)
export const clearToken = () => localStorage.removeItem(TOKEN_KEY)
export const setToken = (t) => localStorage.setItem(TOKEN_KEY, t)

// Sign-in links look like /join/<token> (player) or /view/<token> (read-only).
// Save the token, then drop it from the address bar so it isn't shared by accident.
// Returns 'join', 'view' or null so the app can welcome a fresh sign-in.
export function captureTokenFromUrl() {
  const m = location.pathname.match(/^\/(join|view)\/([\w-]+)$/)
  if (!m) return null
  localStorage.setItem(TOKEN_KEY, m[2])
  history.replaceState(null, '', '/')
  return m[1]
}

export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

export async function api(method, path, body) {
  const res = await fetch(`/api${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${getToken() || ''}`,
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, data.error || `Request failed (${res.status})`)
  return data
}

// ---- golf formatting --------------------------------------------------------

export const fmtScore = (n) => (n === 0 ? 'E' : n > 0 ? `+${n}` : `\u2212${-n}`)

export const ITEMS = [
  { field: 'beers', label: 'Beer / mixed drink', emoji: '🍺', points: -1 },
  { field: 'shots', label: 'Shot', emoji: '🥃', points: -2 },
  { field: 'waters', label: 'Water / N.A.', emoji: '💧', points: 1 },
  { field: 'food', label: 'Food', emoji: '🥪', points: 1 },
]

// ---- schedule ---------------------------------------------------------------

// Offset (ms) of a time zone from UTC at a given instant, via Intl.
function tzOffset(timeZone, date) {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-US', {
      timeZone,
      hourCycle: 'h23',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
      .formatToParts(date)
      .map((p) => [p.type, p.value]),
  )
  const asUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second)
  return asUtc - date.getTime()
}

// "2026-12-30" + "11:00" wall time in `timeZone` -> Date
function zoned(dateStr, timeStr, timeZone) {
  const [y, mo, d] = dateStr.split('-').map(Number)
  const [h, mi] = timeStr.split(':').map(Number)
  const guess = new Date(Date.UTC(y, mo - 1, d, h, mi))
  return new Date(guess.getTime() - tzOffset(timeZone, guess))
}

// Adds .start and .end (Date) to every hole. A start time earlier than the one before it
// is taken to be after midnight.
// Test mode (schedule.test = {minutesPerHole}): times are relative to when an admin actually
// started the round, so a full rehearsal can run at any time of day.
export function buildSchedule(schedule, startedAt) {
  if (schedule.test) {
    const step = schedule.test.minutesPerHole * 60000
    const anchor = startedAt ? new Date(startedAt).getTime() : Date.now()
    const holes = schedule.holes.map((h, i) => ({
      ...h,
      start: new Date(anchor + i * step),
      end: new Date(anchor + (i + 1) * step),
    }))
    return { ...schedule, holes, finish: holes[holes.length - 1].end }
  }
  const { eventDate, timeZone, finishLocal } = schedule
  let dayShift = 0
  let prev = null
  const holes = schedule.holes.map((h) => {
    let start = zoned(eventDate, h.startTimeLocal, timeZone)
    start = new Date(start.getTime() + dayShift * 864e5)
    if (prev && start < prev) {
      dayShift += 1
      start = new Date(start.getTime() + 864e5)
    }
    prev = start
    return { ...h, start }
  })
  const [fd, ft] = finishLocal.split('T')
  const finish = zoned(fd, ft, timeZone)
  holes.forEach((h, i) => (h.end = i + 1 < holes.length ? holes[i + 1].start : finish))
  return { ...schedule, holes, finish }
}

export function fmtTime(date, timeZone) {
  return date.toLocaleTimeString('en-US', { timeZone, hour: 'numeric', minute: '2-digit' })
}

export function fmtDuration(ms) {
  const mins = Math.round(Math.abs(ms) / 60000)
  if (mins < 60) return `${mins} min`
  if (mins >= 1440) return `${Math.floor(mins / 1440)} d ${Math.floor((mins % 1440) / 60)} h`
  return `${Math.floor(mins / 60)} h ${mins % 60} min`
}

// ---- geo --------------------------------------------------------------------

export function distanceMeters(a, b) {
  const R = 6371000
  const rad = (x) => (x * Math.PI) / 180
  const dLat = rad(b.latitude - a.latitude)
  const dLon = rad(b.longitude - a.longitude)
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(rad(a.latitude)) * Math.cos(rad(b.latitude)) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(s))
}

// Straight-line distance x 1.3 for street grid, at a relaxed group pace of 75 m/min.
export const walkMinutes = (meters) => Math.max(1, Math.ceil((meters * 1.3) / 75))

export const fmtDistance = (m) =>
  m < 300 ? `${Math.round((m * 3.281) / 10) * 10} ft` : `${(m / 1609.34).toFixed(1)} mi`

// Must match GEOFENCE_M in the backend: locations farther than this from every bar are never sent.
export const GEOFENCE_M = 805

export const nearestBar = (pos, holes) =>
  holes.map((h) => ({ h, d: distanceMeters(pos, h) })).sort((a, b) => a.d - b.d)[0]

export const fmtAgo = (iso, now) => {
  const mins = Math.floor((now - new Date(iso)) / 60000)
  return mins < 1 ? 'just now' : `${fmtDuration(mins * 60000)} ago`
}

// ---- maps -------------------------------------------------------------------
// iPhones default to Apple Maps; Android hands a geo: link to whatever map app the phone
// uses; everything else gets Google Maps. People can switch to Google Maps on the Now tab.

const MAPS_KEY = 'bargolf.maps'
const ua = navigator.userAgent
export const isIOS = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)
export const isAndroid = /Android/.test(ua)
export const defaultMaps = isIOS ? 'apple' : isAndroid ? 'device' : 'google'
export const getMapsPref = () => localStorage.getItem(MAPS_KEY) || defaultMaps
export const setMapsPref = (v) => {
  localStorage.setItem(MAPS_KEY, v)
  window.dispatchEvent(new Event(MAPS_KEY))
}
export const onMapsPref = (cb) => {
  window.addEventListener(MAPS_KEY, cb)
  return () => window.removeEventListener(MAPS_KEY, cb)
}

// place: {latitude, longitude, name?}. directions: walking directions instead of a pin.
export function mapsUrl(place, directions = false) {
  const ll = `${place.latitude},${place.longitude}`
  const q = encodeURIComponent(place.name || ll)
  switch (getMapsPref()) {
    case 'apple':
      return directions ? `https://maps.apple.com/?daddr=${ll}&dirflg=w` : `https://maps.apple.com/?ll=${ll}&q=${q}`
    case 'device':
      return `geo:${ll}?q=${ll}(${q})`
    default:
      return directions
        ? `https://www.google.com/maps/dir/?api=1&travelmode=walking&destination=${ll}`
        : `https://www.google.com/maps/search/?api=1&query=${ll}`
  }
}
