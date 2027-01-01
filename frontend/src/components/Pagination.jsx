export default function Pagination({ data, onChange }) {
  const pages = Math.ceil(data.total / data.page_size)
  if (pages <= 1) return null

  return (
    <nav className="pagination" aria-label="Pages">
      <button type="button" className="button" disabled={data.page <= 1} onClick={() => onChange(data.page - 1)}>
        Previous
      </button>
      <span>Page {data.page} of {pages}</span>
      <button type="button" className="button" disabled={data.page >= pages} onClick={() => onChange(data.page + 1)}>
        Next
      </button>
    </nav>
  )
}
