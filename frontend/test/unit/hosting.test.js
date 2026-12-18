import assert from 'node:assert/strict'
import test from 'node:test'

import { featureFor, granted, isHosted, nativeStorage, setHostBridge } from '../../src/shared/lib/hosting.js'

function memoryStorage() {
  const map = new Map()
  return {
    get length() {
      return map.size
    },
    key: (i) => [...map.keys()][i] ?? null,
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k)
  }
}

test('独立模式不限制菜单，嵌入模式只放行宿主授予的能力', () => {
  setHostBridge(null)
  assert.equal(isHosted(), false)
  assert.equal(granted('mcp', 'manage'), true)
  setHostBridge({ grants: ['mcp:view'], scope: '21:27' })
  try {
    assert.equal(isHosted(), true)
    assert.equal(granted('mcp'), true)
    assert.equal(granted('mcp', 'manage'), false)
    assert.equal(granted('knowledge'), false)
  } finally {
    setHostBridge(null)
  }
})

test('嵌入模式的本地存储按租户与员工隔离，清空只影响本身份', () => {
  globalThis.localStorage = memoryStorage()
  localStorage.setItem('theme', 'dark')
  try {
    setHostBridge({ grants: [], scope: '21:27' })
    const mine = nativeStorage('localStorage')
    mine.setItem('theme', 'light')
    setHostBridge({ grants: [], scope: '21:28' })
    const other = nativeStorage('localStorage')
    assert.equal(other.getItem('theme'), null)
    other.setItem('theme', 'auto')
    mine.clear()
    assert.equal(localStorage.getItem('studio:21:27:theme'), null)
    assert.equal(localStorage.getItem('studio:21:28:theme'), 'auto')
    assert.equal(localStorage.getItem('theme'), 'dark', '宿主自身的存储不受影响')
  } finally {
    setHostBridge(null)
    delete globalThis.localStorage
  }
})

test('路由映射到芋道菜单能力', () => {
  assert.equal(featureFor({ path: '/agent-manage', query: { tab: 'providers' } }), 'models')
  assert.equal(featureFor({ path: '/extensions', query: { tab: 'mcp' } }), 'mcp')
  assert.equal(featureFor({ path: '/extensions/knowledge-bases/k1', query: { section: 'evaluation' } }), 'evaluation')
  assert.equal(featureFor({ path: '/station/usage', query: {} }), 'usage')
  assert.equal(featureFor({ path: '/agent/abc', query: {} }), 'chat')
  assert.equal(featureFor({ path: '/unknown', query: {} }), null)
})
