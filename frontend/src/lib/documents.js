import { api } from './api'

// A guest's résumé or job description waits in the browser as a draft,
// { text } or { file }, until they sign in (T-179). Then it is saved like any
// other document; returns the new document's id.
export function isDraft(value) {
  return Boolean(value) && typeof value === 'object'
}

export async function saveDraft(kind, draft) {
  let body
  if (draft.file) {
    body = new FormData()
    body.append('kind', kind)
    body.append('file', draft.file)
  } else {
    body = { kind, text: draft.text }
  }
  return (await api('/documents', { method: 'POST', body })).document.id
}
