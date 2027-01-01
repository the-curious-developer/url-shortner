import { useEffect, useState } from 'react'
import * as api from './api.js'

// Loads one page of the user's links. Pass null for withToken to load nothing.
export default function useLinkPage(withToken, includeDeleted) {
  const [page, setPage] = useState(1)
  const [version, setVersion] = useState(0) // Bumped to load the same page again.
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const active = Boolean(withToken)

  useEffect(() => {
    if (!active) {
      setData(null)
      setPage(1)
      return
    }
    let stale = false // A newer request has replaced this one.
    withToken((token) => api.listLinks(token, page, includeDeleted))
      .then((result) => {
        if (stale) return
        // Deleting the only link of the last page leaves it empty.
        if (result.items.length === 0 && page > 1) setPage(page - 1)
        else setData(result)
        setError('')
      })
      .catch((err) => {
        if (!stale) setError(err.message)
      })
    return () => {
      stale = true
    }
  }, [active, page, version, includeDeleted])

  const show = (next) => {
    setPage(next)
    setVersion((current) => current + 1)
  }

  return { data, error, show, reload: () => setVersion((current) => current + 1) }
}
