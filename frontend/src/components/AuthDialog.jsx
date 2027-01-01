import { useEffect, useRef, useState } from 'react'
import * as api from '../api.js'

export default function AuthDialog({ mode, notice, onChangeMode, onClose, onSuccess }) {
  const dialog = useRef(null)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const signup = mode === 'signup'

  useEffect(() => {
    const element = dialog.current
    element.showModal()
    return () => element.close()
  }, [])

  async function submit(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      if (signup) await api.register(email, password)
      onSuccess(email.toLowerCase(), await api.login(email, password))
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }

  function switchMode() {
    setError('')
    onChangeMode(signup ? 'login' : 'signup')
  }

  return (
    <dialog
      ref={dialog}
      className="popup auth"
      aria-labelledby="auth-title"
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
    >
      <button type="button" className="auth-close" aria-label="Close" onClick={onClose}>×</button>
      <h2 id="auth-title">{signup ? 'Sign Up' : 'Login'}</h2>
      {notice && <p className="auth-notice">{notice}</p>}
      <form onSubmit={submit}>
        <label>
          Email
          <input
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete={signup ? 'new-password' : 'current-password'}
            required
            minLength={signup ? 8 : undefined}
            maxLength={256}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {signup && <small>At least 8 characters</small>}
        </label>
        <p className="auth-error" role="alert">{error}</p>
        <button type="submit" className="button" disabled={busy}>
          {busy ? 'Please wait…' : signup ? 'Create account' : 'Login'}
        </button>
      </form>
      <p className="auth-switch">
        {signup ? 'Already have an account?' : 'New here?'}{' '}
        <button type="button" className="text-button" onClick={switchMode}>
          {signup ? 'Login' : 'Sign Up'}
        </button>
      </p>
    </dialog>
  )
}
