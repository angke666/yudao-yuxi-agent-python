/** Host identity is read for each request and never persisted as a Yuxi credential. */
let bridge
export function setHostBridge(value) {
  bridge = value
}
export function isHosted() {
  return !!bridge
}
export function hostHeaders() {
  return bridge ? bridge.headers() : {}
}
export function nativeUrl(path) {
  if (!bridge) return path
  const url = new URL(path, location.origin)
  if (url.origin !== location.origin || !url.pathname.startsWith('/api/'))
    throw new Error('工作台请求地址无效')
  return '/admin-api/ai-platform/studio' + url.pathname + url.search
}
export function nativeFetch(path, options = {}) {
  if (!bridge) {
    if (import.meta.env?.MODE === 'yudao') throw new Error('工作台已关闭')
    return fetch(path, options)
  }
  const headers = new Headers(options.headers)
  for (const [key, value] of Object.entries(hostHeaders())) headers.set(key, value)
  return fetch(nativeUrl(path), { ...options, headers, redirect: 'error' }).then(
    async (response) => {
      if (
        response.ok &&
        !response.headers.has('X-Yuxi-Native') &&
        response.headers.get('content-type')?.includes('application/json')
      ) {
        const value = await response
          .clone()
          .json()
          .catch(() => null)
        if (
          value &&
          typeof value.code === 'number' &&
          value.code !== 0 &&
          'msg' in value &&
          'data' in value
        )
          return new Response(JSON.stringify({ detail: value.msg }), {
            status: [401, 403, 404, 409, 429].includes(value.code) ? value.code : 502,
            headers: { 'Content-Type': 'application/json' }
          })
      }
      return response
    }
  )
}

export function hostContext() {
  return bridge
}
export function featureFor(route) {
  const tab = route.query?.tab
  if (route.path.startsWith('/station/')) return route.path.slice('/station/'.length)
  if (route.path.startsWith('/agent-manage'))
    return (
      { providers: 'models', schedules: 'schedules', integration: 'integration' }[tab] || 'agents'
    )
  if (
    route.path.startsWith('/extensions/knowledge-bases/') &&
    (route.path.includes('/evaluation/') || route.query.section === 'evaluation')
  )
    return 'evaluation'
  if (route.path.startsWith('/extensions/knowledge-bases/')) return 'knowledge'
  if (route.path.startsWith('/extensions/mcp/')) return 'mcp'
  if (route.path.startsWith('/extensions/skill/')) return 'skills'
  if (route.path === '/extensions') return tab || 'knowledge'
  if (route.path === '/workspace') return 'space'
  if (route.path === '/dashboard') return tab === 'feedback' ? 'feedback' : 'analytics'
  if (route.path === '/agent' || route.path.startsWith('/agent/')) return 'chat'
  return null
}

// Storage objects retain the identity for which the owning store was created.
export function nativeStorage(kind) {
  const storage = globalThis[kind]
  if (!bridge) return storage
  const prefix = 'studio:' + bridge.scope + ':'
  const keys = () =>
    Array.from({ length: storage.length }, (_, i) => storage.key(i)).filter((k) =>
      k?.startsWith(prefix)
    )
  return {
    get length() {
      return keys().length
    },
    key(i) {
      return keys()[i]?.slice(prefix.length) ?? null
    },
    getItem(k) {
      return storage.getItem(prefix + k)
    },
    setItem(k, v) {
      storage.setItem(prefix + k, v)
    },
    removeItem(k) {
      storage.removeItem(prefix + k)
    },
    clear() {
      for (const k of keys()) storage.removeItem(k)
    }
  }
}

export function granted(section, action = 'view') {
  return !bridge || bridge.grants.includes(section + ':' + action)
}
