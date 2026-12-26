import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import { captureTokenFromUrl } from './lib.js'
import './styles.css'

const signedInVia = captureTokenFromUrl()

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App signedInVia={signedInVia} />
  </StrictMode>,
)
