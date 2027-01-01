import { useState } from 'react'
import * as api from './api.js'
import * as storage from './storage.js'
import useLinkPage from './useLinkPage.js'
import Analytics from './components/Analytics.jsx'
import AuthDialog from './components/AuthDialog.jsx'
import Boost from './components/Boost.jsx'
import Footer from './components/Footer.jsx'
import Header from './components/Header.jsx'
import Hero from './components/Hero.jsx'
import LinkItem from './components/LinkItem.jsx'
import Pagination from './components/Pagination.jsx'
import ShortenForm from './components/ShortenForm.jsx'
import Statistics from './components/Statistics.jsx'

export default function App() {
  const [session, setSession] = useState(storage.loadSession) // { email, token } or null
  const [view, setView] = useState('links') // 'links' or 'analytics', after login
  const [dialog, setDialog] = useState(null) // { mode: 'login' | 'signup', notice } or null

  const openDialog = (mode, notice = '') => setDialog({ mode, notice })

  function startSession(email, token) {
    const next = { email, token }
    storage.saveSession(next)
    setSession(next)
    setView('links')
    setDialog(null)
  }

  function endSession() {
    storage.clearSession()
    setSession(null)
  }

  // Runs an API call that needs a login. An expired login opens the login dialog.
  async function withToken(call) {
    try {
      return await call(session.token)
    } catch (error) {
      if (error.status === 401) {
        endSession()
        openDialog('login', 'Your session has expired. Please log in again.')
      }
      throw error
    }
  }

  async function handleLogout() {
    endSession()
    // The browser has already forgotten the token, so a failed call changes nothing.
    await api.logout(session.token).catch(() => {})
  }

  // The Links page. It loads only while that page is open.
  const links = useLinkPage(session && view === 'links' ? withToken : null, false)

  // Returns false when the visitor has to log in first.
  async function handleShorten(input) {
    if (!session) {
      openDialog('login', 'Log in or sign up to shorten your link.')
      return false
    }
    await withToken((token) => api.createLink(token, input))
    links.show(1) // The new link is the first on page 1.
    return true
  }

  async function handleUpdate(code, longUrl) {
    await withToken((token) => api.updateLink(token, code, longUrl))
    links.reload()
  }

  async function handleDelete(code) {
    try {
      await withToken((token) => api.deleteLink(token, code))
    } catch (error) {
      if (error.status !== 404) throw error // Already gone on the server.
    }
    links.reload()
  }

  const getClicks = (code) => withToken((token) => api.getClicks(token, code))

  return (
    <>
      <Header
        email={session?.email}
        view={view}
        onChangeView={setView}
        onLogin={() => openDialog('login')}
        onSignup={() => openDialog('signup')}
        onLogout={handleLogout}
      />
      <main>
        {session ? (
          <section className="dashboard-intro container">
            <h1>{view === 'links' ? 'Your links' : 'Analytics'}</h1>
            <p>
              {view === 'links'
                ? 'Shorten a link, then track, edit or delete it below.'
                : 'See how often your links are clicked.'}
            </p>
          </section>
        ) : (
          <Hero onGetStarted={() => openDialog('signup')} />
        )}
        <div className={session ? 'gray-section dashboard' : 'gray-section'}>
          {session && view === 'analytics' ? (
            <div className="container">
              <Analytics withToken={withToken} />
            </div>
          ) : (
            <section className="container" aria-label="Shorten a link">
              <ShortenForm onShorten={handleShorten} />
              {links.error && <p className="load-error" role="alert">{links.error}</p>}
              {session && links.data?.items.length > 0 && (
                <>
                  <ul className="links">
                    {links.data.items.map((link) => (
                      <LinkItem
                        key={link.short_code}
                        link={link}
                        onGetClicks={() => getClicks(link.short_code)}
                        onUpdate={(longUrl) => handleUpdate(link.short_code, longUrl)}
                        onDelete={() => handleDelete(link.short_code)}
                      />
                    ))}
                  </ul>
                  <Pagination data={links.data} onChange={links.show} />
                </>
              )}
              {session && links.data?.total === 0 && (
                <p className="no-links">You have no links yet. Add your first one above.</p>
              )}
            </section>
          )}
          {!session && <Statistics />}
        </div>
        {!session && <Boost onGetStarted={() => openDialog('signup')} />}
      </main>
      <Footer />
      {dialog && (
        <AuthDialog
          mode={dialog.mode}
          notice={dialog.notice}
          onChangeMode={(mode) => openDialog(mode)}
          onClose={() => setDialog(null)}
          onSuccess={startSession}
        />
      )}
    </>
  )
}
