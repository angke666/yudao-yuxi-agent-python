/** 嵌入芋道时由宿主注入的能力：身份范围、授权菜单与存储隔离。只描述状态，不发起 HTTP。 */
let bridge
export function setHostBridge(value) {
  bridge = value
}
export function isHosted() {
  return !!bridge
}
export function hostContext() {
  return bridge
}
export function granted(section, action = 'view') {
  return !bridge || bridge.grants.includes(section + ':' + action)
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
  if (route.path === '/system-manage')
    return (
      { providers: 'models', integration: 'integration', overview: 'analytics', feedback: 'feedback' }[
        tab
      ] || null
    )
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
