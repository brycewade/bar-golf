import { marked } from 'marked'
import rules from './rules.md?raw'

// rules.md is written by us and bundled at build time, so rendering it as HTML is safe.
const html = marked.parse(rules)

export default function Rules() {
  return <section className="card rules" dangerouslySetInnerHTML={{ __html: html }} />
}
