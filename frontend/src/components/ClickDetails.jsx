import { useEffect, useRef, useState } from 'react'
import * as api from '../api.js'
import Pagination from './Pagination.jsx'

// Shows a time in the viewer's zone, followed by its offset, such as GMT+5:30.
const TIME_FORMAT = new Intl.DateTimeFormat(undefined, {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  timeZoneName: 'shortOffset',
})

export default function ClickDetails({ link, withToken, onClose }) {
  const dialog = useRef(null)
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const element = dialog.current
    element.showModal()
    return () => element.close()
  }, [])

  useEffect(() => {
    let stale = false // A newer request has replaced this one.
    withToken((token) => api.listClicks(token, link.short_code, page))
      .then((result) => {
        if (stale) return
        setData(result)
        setError('')
      })
      .catch((err) => {
        if (!stale) setError(err.message)
      })
    return () => {
      stale = true
    }
  }, [link.short_code, page])

  return (
    <dialog
      ref={dialog}
      className="popup details"
      aria-labelledby="details-title"
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
    >
      <button type="button" className="auth-close" aria-label="Close" onClick={onClose}>×</button>
      <h2 id="details-title">Click details</h2>
      <p className="details-link">/{link.short_code}</p>
      {error && <p className="load-error" role="alert">{error}</p>}
      {!data && !error && <p role="status">Loading…</p>}
      {data?.clicks === 0 && <p>No clicks yet.</p>}
      {data?.clicks > 0 && (
        <>
          <div className="details-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">Time</th>
                  <th scope="col">Device</th>
                  <th scope="col">Country</th>
                  <th scope="col">Referrer</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((click, index) => (
                  <tr key={index}>
                    <td>{TIME_FORMAT.format(new Date(click.clicked_at))}</td>
                    <td>{click.device_type ?? 'Unknown'}</td>
                    <td>{click.country ?? 'Unknown'}</td>
                    <td className="details-referrer" title={click.referrer ?? undefined}>
                      {click.referrer ?? 'None'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination data={{ ...data, total: data.clicks }} onChange={setPage} />
        </>
      )}
    </dialog>
  )
}
