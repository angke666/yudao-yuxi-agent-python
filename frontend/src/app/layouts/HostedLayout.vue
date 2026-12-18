<script setup>
import SessionNavigation from '@/modules/session/ui/SessionNavigation.vue'
import { healthApi } from '@/apis/system_api'
import { hostContext } from '@/shared/lib/hosting'
import { ref, provide, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { createSessionRouteCache } from './sessionRouteCache'
const cache = createSessionRouteCache(useRouter())
onBeforeUnmount(cache.dispose)
const showHistory = ref(false)
const knowledgeEnabled = ref(null)
provide('knowledgeEnabled', knowledgeEnabled)
provide('settingsModal', { openSettingsModal: () => {}, closeSettingsModal: () => {} })
onMounted(async () => {
  try {
    const data = await healthApi.getDiscovery()
    knowledgeEnabled.value = data?.capabilities?.features?.knowledge === true
  } catch {
    knowledgeEnabled.value = false
  }
})
</script>
<template>
  <section class="studio-pane">
    <template v-if="hostContext()?.section === 'chat'">
      <a-button class="history-toggle" size="small" @click="showHistory = !showHistory">
        {{ showHistory ? '关闭会话列表' : '我的会话' }}
      </a-button>
      <SessionNavigation v-if="showHistory" :visible="true" />
    </template>
    <router-view v-slot="{ Component, route }">
      <component :is="Component" :key="cache.key(route)" @session-created="cache.adopt" />
    </router-view>
  </section>
</template>
<style scoped>
/* 撑满宿主给定的容器，只保留宿主一层滚动。 */
.studio-pane {
  position: relative;
  min-width: 0;
  height: 100%;
  overflow: auto;
}
.history-toggle {
  margin: 8px 0;
}
</style>
