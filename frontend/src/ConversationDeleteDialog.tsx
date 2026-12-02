import { useEffect, useRef, useState, type FormEvent } from 'react'
import { errorText, type ConversationSummary } from './api'
import { Notice } from './Content'

export function ConversationDeleteDialog({ item, onClose, onDelete }: {
  item: ConversationSummary
  onClose: () => void
  onDelete: (item: ConversationSummary) => Promise<void>
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  async function confirm(event: FormEvent) {
    event.preventDefault()
    if (pending) return
    setPending(true)
    setError('')
    try {
      await onDelete(item)
      onClose()
    } catch (reason) {
      setError(errorText(reason))
      setPending(false)
    }
  }

  return <dialog className="delete-dialog" ref={dialog} aria-labelledby="delete-conversation-title"
    aria-describedby="delete-conversation-description" onCancel={event => {
      event.preventDefault()
      if (!pending) onClose()
    }}>
    <form onSubmit={confirm}>
      <h2 id="delete-conversation-title">대화 삭제</h2>
      <p className="delete-dialog-name">{item.title}</p>
      <p id="delete-conversation-description">대화와 조사 결과를 삭제합니다. 진행 중인 조사가 있으면 중단합니다.</p>
      {error && <Notice>{error}</Notice>}
      <div className="delete-dialog-actions">
        <button type="button" className="secondary" onClick={onClose} disabled={pending}>취소</button>
        <button type="submit" className="danger" disabled={pending}>{pending ? '삭제 중…' : '삭제'}</button>
      </div>
    </form>
  </dialog>
}
