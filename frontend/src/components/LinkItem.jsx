import { useEffect, useRef, useState } from 'react'
import ConfirmDialog from './ConfirmDialog.jsx'

export default function LinkItem({ link, onGetClicks, onUpdate, onDelete }) {
  const [clicks, setClicks] = useState(link.clicks)
  const [copied, setCopied] = useState(false)
  const [draft, setDraft] = useState(null) // The new destination while editing, or null.
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirming, setConfirming] = useState(false)
  const copyTimer = useRef()

  async function refreshClicks() {
    try {
      setClicks(await onGetClicks())
    } catch {
      setError('Could not refresh the clicks.')
    }
  }

  // A reloaded page brings newer counts.
  useEffect(() => {
    setClicks(link.clicks)
  }, [link])

  useEffect(() => () => clearTimeout(copyTimer.current), [])

  async function copy() {
    try {
      await navigator.clipboard.writeText(link.short_url)
      setError('')
      setCopied(true)
      clearTimeout(copyTimer.current)
      copyTimer.current = setTimeout(() => setCopied(false), 3000)
    } catch {
      setError('Could not copy. Please copy the link by hand.')
    }
  }

  async function run(action) {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  function save(event) {
    event.preventDefault()
    run(async () => {
      await onUpdate(draft.trim())
      setDraft(null)
    })
  }

  function remove() {
    setConfirming(false)
    run(onDelete)
  }

  const expired = link.expires_at && new Date(link.expires_at) <= new Date()

  return (
    <li className="link">
      {draft === null ? (
        <p className="link-long" title={link.long_url}>{link.long_url}</p>
      ) : (
        <form className="link-edit" onSubmit={save}>
          <input
            autoFocus
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            aria-label="New destination"
          />
          <button type="submit" className="text-button" disabled={busy}>Save</button>
          <button type="button" className="text-button" onClick={() => setDraft(null)}>Cancel</button>
        </form>
      )}
      <a className="link-short" href={link.short_url} target="_blank" rel="noreferrer">
        {link.short_url}
      </a>
      <button type="button" className={copied ? 'button copy copied' : 'button copy'} onClick={copy}>
        {copied ? 'Copied!' : 'Copy'}
      </button>
      <div className="link-details">
        <button type="button" className="text-button" title="Refresh clicks" onClick={refreshClicks}>
          {clicks} {clicks === 1 ? 'click' : 'clicks'}
        </button>
        {link.expires_at && (
          <span>
            {expired ? 'Expired' : 'Expires'} {new Date(link.expires_at).toLocaleString()}
          </span>
        )}
        <button type="button" className="text-button" onClick={() => setDraft(link.long_url)}>Edit</button>
        <button type="button" className="text-button danger" disabled={busy} onClick={() => setConfirming(true)}>Delete</button>
        {error && <span className="link-error" role="alert">{error}</span>}
      </div>
      {confirming && (
        <ConfirmDialog
          title="Delete link?"
          confirmLabel="Delete"
          onConfirm={remove}
          onCancel={() => setConfirming(false)}
        >
          <p className="confirm-link">{link.short_url}</p>
          <p>It will stop working and cannot be restored.</p>
        </ConfirmDialog>
      )}
    </li>
  )
}
