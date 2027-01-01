import { useEffect, useRef } from 'react'

export default function ConfirmDialog({ title, children, confirmLabel, onConfirm, onCancel }) {
  const dialog = useRef(null)

  useEffect(() => {
    const element = dialog.current
    element.showModal() // Focuses the first button, Cancel, so Enter does not delete.
    return () => element.close()
  }, [])

  return (
    <dialog
      ref={dialog}
      className="popup confirm"
      aria-labelledby="confirm-title"
      aria-describedby="confirm-text"
      onCancel={(event) => {
        event.preventDefault()
        onCancel()
      }}
    >
      <h2 id="confirm-title">{title}</h2>
      <div id="confirm-text">{children}</div>
      <div className="confirm-actions">
        <button type="button" className="button secondary" onClick={onCancel}>Cancel</button>
        <button type="button" className="button destructive" onClick={onConfirm}>
          {confirmLabel}
        </button>
      </div>
    </dialog>
  )
}
