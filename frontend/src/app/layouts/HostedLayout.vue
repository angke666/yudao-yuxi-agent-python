<script setup>
import SessionNavigation from '@/modules/session/ui/SessionNavigation.vue'
import { hostContext } from '@/apis/hosted_transport'
import { ref, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { createSessionRouteCache } from './sessionRouteCache'
const cache = createSessionRouteCache(useRouter())
onBeforeUnmount(cache.dispose)
const showHistory = ref(false)
</script>
<template>
  <section class="studio-pane">
    <template v-if="hostContext()?.section === 'chat'">
      <button class="history-toggle" @click="showHistory = !showHistory">
        {{ showHistory ? '关闭会话列表' : '我的会话' }}
      </button>
      <SessionNavigation v-if="showHistory" :visible="true" />
    </template>
    <router-view v-slot="{ Component, route }">
      <component :is="Component" :key="cache.key(route)" @session-created="cache.adopt" />
    </router-view>
  </section>
</template>
<style scoped>
.studio-pane {
  position: relative;
  min-width: 0;
  height: min(80dvh, 960px);
  overflow: auto;
}
.history-toggle {
  padding: 5px 12px;
  cursor: pointer;
}
</style>
