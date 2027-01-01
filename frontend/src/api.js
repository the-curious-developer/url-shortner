// Every call to the FastAPI backend goes through this file.

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

function errorMessage(detail) {
  if (detail === 'LOGIN_BAD_CREDENTIALS') return 'Wrong email or password'
  if (typeof detail === 'string') return detail
  // FastAPI reports invalid fields as a list.
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg
  return 'Something went wrong. Please try again.'
}

async function request(path, { method = 'GET', token, json, form } = {}) {
  const headers = {}
  let body
  if (token) headers.Authorization = `Bearer ${token}`
  if (json) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(json)
  } else if (form) {
    body = new URLSearchParams(form)
  }

  let response
  try {
    response = await fetch(`/api/v1${path}`, { method, headers, body })
  } catch {
    throw new ApiError('Cannot reach the server. Please try again.', 0)
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) throw new ApiError(errorMessage(data?.detail), response.status)
  return data
}

const linkPath = (code) => `/url/${encodeURIComponent(code)}`

export const register = (email, password) =>
  request('/user', { method: 'POST', json: { email, password } })

export const login = async (email, password) => {
  const data = await request('/auth/login', { method: 'POST', form: { username: email, password } })
  return data.access_token
}

export const logout = (token) => request('/auth/logout', { method: 'POST', token })

export const createLink = async (token, { longUrl, alias, expiresAt }) => {
  const json = { long_url: longUrl, alias: alias || null, expires_at: expiresAt || null }
  const data = await request('/url', { method: 'POST', token, json })
  return data.short_url
}

export const listLinks = (token, page, includeDeleted) =>
  request(`/url?page=${page}&include_deleted=${includeDeleted}`, { token })

export const listClicks = (token, code, page) =>
  request(`${linkPath(code)}/clicks?page=${page}`, { token })

export const updateLink = (token, code, longUrl) =>
  request(linkPath(code), { method: 'PUT', token, json: { long_url: longUrl } })

export const deleteLink = (token, code) => request(linkPath(code), { method: 'DELETE', token })

export const getClicks = async (token, code) =>
  (await request(`${linkPath(code)}/clicks`, { token })).clicks
