import { useSyncExternalStore } from 'react'
import { getMapsPref, mapsUrl, onMapsPref } from './lib.js'

// Opens a place (or walking directions to it) in the person's map app.
export default function MapLink({ place, directions = false, className, children }) {
  useSyncExternalStore(onMapsPref, getMapsPref) // re-render when the map app choice changes
  const href = mapsUrl(place, directions)
  const web = href.startsWith('https:')
  return (
    <a className={className} href={href} {...(web ? { target: '_blank', rel: 'noreferrer' } : {})}>
      {children}
    </a>
  )
}
