import { useInfoStore } from '@/modules/settings/model/info'
import { setHostBridge, nativeStorage } from '../shared/lib/hosting.js'
import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createPersistedState } from 'pinia-plugin-persistedstate'

import App from './App.vue'
import { createNativeRouter } from './router/index.js'

import Antd, { Spin } from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import '@/assets/css/main.css'
import AntEmpty from '@/shared/ui/AntEmpty'

Spin.setDefaultIndicator({
  indicator: () =>
    h(
      'div',
      { class: 'yuxi-loading', 'aria-hidden': 'true' },
      Array.from({ length: 5 }, () => h('div'))
    )
})

export async function mountStudio(target, bridge, entry = '/agent') {
  setHostBridge(bridge)
  const router = createNativeRouter()
  const app = createApp(App)
  if (bridge)
    app.provide('themeEnvironment', {
      element: bridge.element,
      storage: nativeStorage('localStorage'),
      theme: bridge.theme || null
    })
  const pinia = createPinia()
  pinia.use(createPersistedState({ storage: nativeStorage('localStorage') }))

  app.use(pinia)
  if (bridge) {
    router.afterEach((to, _from, failure) => {
      if (!failure) bridge.location?.(to.fullPath)
    })
    await router.replace(entry)
  }
  app.use(router)
  app.use(Antd)
  app.component('a-empty', AntEmpty)

  // 预加载信息配置
  const infoStore = useInfoStore()
  infoStore.loadInfoConfig()

  await router.isReady()
  app.mount(target)
  return {
    navigate: (path) => router.replace(path),
    unmount() {
      app.unmount()
      setHostBridge(null)
    }
  }
}

if (import.meta.env.MODE !== 'yudao') void mountStudio('#app', null)
