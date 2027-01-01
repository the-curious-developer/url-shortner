import { useState } from 'react'
import useLinkPage from '../useLinkPage.js'
import ClickDetails from './ClickDetails.jsx'
import Pagination from './Pagination.jsx'

// Deleted links are included, because their clicks are kept.
export default function Analytics({ withToken }) {
  const { data, error, show, reload } = useLinkPage(withToken, true)
  const [selected, setSelected] = useState(null) // The link whose clicks are shown.

  if (error) {
    return (
      <div className="no-links">
        <p className="load-error" role="alert">{error}</p>
        <button type="button" className="text-button" onClick={reload}>Try again</button>
      </div>
    )
  }
  if (!data) return <p className="no-links" role="status">Loading clicks…</p>
  if (data.total === 0) return <p className="no-links">You have no links to report on yet.</p>

  // Bars compare the links of this page.
  const most = Math.max(1, ...data.items.map((link) => link.clicks))

  return (
    <div className="analytics">
      <dl className="totals">
        <div><dt>Total clicks</dt><dd>{data.total_clicks.toLocaleString()}</dd></div>
        <div><dt>Links</dt><dd>{data.total.toLocaleString()}</dd></div>
      </dl>
      <section className="clicks-panel">
        <div className="clicks-title">
          <h2>Clicks per link</h2>
          <button type="button" className="text-button" onClick={reload}>Refresh</button>
        </div>
        <table>
          <thead>
            <tr><th scope="col">Link</th><th scope="col">Clicks</th><th className="details-column" aria-label="Details" /></tr>
          </thead>
          <tbody>
            {data.items.map((link) => (
              <tr key={link.short_code}>
                <th scope="row">
                  {link.is_deleted ? (
                    <span className="deleted-code">/{link.short_code} · Deleted</span>
                  ) : (
                    <a href={link.short_url} target="_blank" rel="noreferrer">/{link.short_code}</a>
                  )}
                  <span title={link.long_url}>{link.long_url}</span>
                </th>
                <td>
                  <div className="bar-row">
                    <span className="bar" style={{ width: `calc((100% - 88px) * ${link.clicks / most})` }} />
                    {link.clicks.toLocaleString()}
                  </div>
                </td>
                <td className="details-column">
                  <button
                    type="button"
                    className="text-button"
                    aria-label={`Details of /${link.short_code}`}
                    onClick={() => setSelected(link)}
                  >
                    Details
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="clicks-note">New clicks can take about 10 seconds to appear.</p>
        <Pagination data={data} onChange={show} />
      </section>
      {selected && (
        <ClickDetails link={selected} withToken={withToken} onClose={() => setSelected(null)} />
      )}
    </div>
  )
}
