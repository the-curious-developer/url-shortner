import { useState } from 'react'

const EMPTY = { longUrl: '', alias: '', expiresAt: '' }

export default function ShortenForm({ onShorten }) {
  const [values, setValues] = useState(EMPTY)
  const [showOptions, setShowOptions] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const change = (event) => {
    setValues({ ...values, [event.target.name]: event.target.value })
    setError('')
  }

  async function submit(event) {
    event.preventDefault()
    const longUrl = values.longUrl.trim()
    if (!longUrl) {
      setError('Please add a link')
      return
    }
    setBusy(true)
    setError('')
    try {
      const created = await onShorten({
        longUrl,
        alias: values.alias.trim(),
        // The picker gives local time without a zone. The API needs one.
        expiresAt: values.expiresAt && new Date(values.expiresAt).toISOString(),
      })
      if (created) {
        setValues(EMPTY)
        setShowOptions(false)
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className={error ? 'shorten has-error' : 'shorten'} onSubmit={submit} noValidate>
      <input
        className="shorten-url"
        type="url"
        name="longUrl"
        value={values.longUrl}
        onChange={change}
        placeholder="Shorten a link here..."
        aria-label="Link to shorten"
        aria-invalid={Boolean(error)}
        aria-describedby="shorten-error"
      />
      <p id="shorten-error" className="shorten-error" role="alert">{error}</p>
      <button type="submit" className="button shorten-submit" disabled={busy}>
        {busy ? 'Shortening…' : 'Shorten It!'}
      </button>
      <button
        type="button"
        className="shorten-toggle"
        aria-expanded={showOptions}
        onClick={() => {
          // Hidden values must not be sent.
          if (showOptions) setValues({ ...values, alias: '', expiresAt: '' })
          setShowOptions(!showOptions)
        }}
      >
        {showOptions ? 'Fewer options' : 'More options'}
      </button>
      {showOptions && (
        <div className="shorten-options">
          <label>
            Custom alias (optional)
            <input name="alias" value={values.alias} onChange={change} placeholder="my-link" maxLength={30} />
          </label>
          <label>
            Expires (optional)
            <input type="datetime-local" name="expiresAt" value={values.expiresAt} onChange={change} />
          </label>
        </div>
      )}
    </form>
  )
}
