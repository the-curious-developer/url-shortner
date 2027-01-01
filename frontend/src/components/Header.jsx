import { useState } from 'react'
import logo from '../images/logo.svg'

export default function Header({ email, view, onChangeView, onLogin, onSignup, onLogout }) {
  const [open, setOpen] = useState(false)

  // Close the mobile menu after any choice.
  const choose = (action) => () => {
    setOpen(false)
    action?.()
  }

  return (
    <header className="header container">
      <a href="#" className="logo">
        <img src={logo} alt="Shortly" width="121" height="33" />
      </a>
      <button
        type="button"
        className="menu-toggle"
        aria-label="Menu"
        aria-expanded={open}
        aria-controls="menu"
        onClick={() => setOpen(!open)}
      >
        <span />
        <span />
        <span />
      </button>
      <nav id="menu" className={open ? 'menu open' : 'menu'} aria-label="Main">
        {email ? (
          <ul className="menu-links">
            {[['links', 'Links'], ['analytics', 'Analytics']].map(([name, label]) => (
              <li key={name}>
                <button
                  type="button"
                  aria-current={view === name ? 'page' : undefined}
                  onClick={choose(() => onChangeView(name))}
                >
                  {label}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <ul className="menu-links">
            <li><a href="#features" onClick={choose()}>Features</a></li>
            <li><a href="#" onClick={choose()}>Pricing</a></li>
            <li><a href="#" onClick={choose()}>Resources</a></li>
          </ul>
        )}
        <div className="menu-account">
          {email ? (
            <>
              <span className="menu-email" title={email}>{email}</span>
              <button type="button" className="button pill small" onClick={choose(onLogout)}>
                Log Out
              </button>
            </>
          ) : (
            <>
              <button type="button" className="menu-login" onClick={choose(onLogin)}>Login</button>
              <button type="button" className="button pill small" onClick={choose(onSignup)}>
                Sign Up
              </button>
            </>
          )}
        </div>
      </nav>
    </header>
  )
}
