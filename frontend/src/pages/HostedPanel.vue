<script setup>
import { granted } from '@/apis/hosted_transport'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { agentApi } from '@/apis/agent_api'
import { dashboardApi } from '@/apis/dashboard_api'
import { knowledgeBaseApi } from '@/apis/knowledge_api'
import CallStats from '@/modules/dashboard/ui/CallStatsComponent.vue'
import Feedback from '@/modules/dashboard/ui/AgentFeedbackList.vue'
import Sandbox from '@/modules/settings/ui/UserSandboxSettingsCard.vue'
import Environment from '@/modules/settings/ui/AgentEnvSettingsCard.vue'
import BasicSettings from '@/modules/settings/ui/BasicSettingsSection.vue'
import OCRSettings from '@/modules/settings/ui/OCRSettingsSection.vue'
import WebSearchSettings from '@/modules/settings/ui/WebSearchSettingsSection.vue'
import BackgroundJobsDrawer from '@/modules/background-jobs/ui/BackgroundJobsDrawer.vue'
import { useBackgroundJobsStore } from '@/modules/background-jobs/model/jobs'
const route = useRoute(),
  router = useRouter(),
  jobs = useBackgroundJobsStore()
const section = computed(() => String(route.params.section))
const rows = ref([]),
  offset = ref(0),
  total = ref(0),
  detail = ref(null),
  error = ref('')
const selected = ref(''),
  prompt = ref(''),
  revision = ref(''),
  editable = ref(false)
async function selectAgent(id) {
  selected.value = id
  editable.value = false
  try {
    const value = await agentApi.getSystemPrompt(id)
    if (selected.value === id) {
      prompt.value = value.text
      revision.value = value.revision
      editable.value = value.editable
    }
  } catch {
    error.value = '提示词读取失败'
  }
}
async function savePrompt() {
  const id = selected.value
  try {
    await agentApi.saveSystemPrompt(id, prompt.value, revision.value)
    await selectAgent(id)
    error.value = '提示词已保存'
  } catch {
    error.value = '保存失败，请重新读取后确认修改'
  }
}
async function read(page = 0) {
  error.value = ''
  try {
    if (section.value === 'prompts') {
      rows.value = (await agentApi.getAgents()).agents
    } else if (section.value === 'sessions') {
      const data = await dashboardApi.listSessions(page)
      rows.value = data.items
      offset.value = page
      total.value = data.total
    } else if (section.value === 'evaluation') {
      rows.value = (await knowledgeBaseApi.getAccessibleKnowledgeBases()).knowledge_bases
    }
  } catch {
    error.value = '读取失败，请核对当前菜单和引擎资源权限'
  }
}
async function open(row) {
  if (section.value === 'evaluation')
    return router.push({
      name: 'ExtensionKnowledgeBaseDetail',
      params: { kbId: row.kb_id },
      query: { section: 'evaluation' }
    })
  detail.value = await dashboardApi.sessionDetail(row.thread_id)
}
onMounted(() => read())
</script>
<template>
  <section class="hosted-panel">
    <template v-if="section === 'prompts'"
      ><label
        >选择智能体
        <select :value="selected" @change="selectAgent($event.target.value)">
          <option disabled value="">请选择</option>
          <option v-for="row in rows" :key="row.slug" :value="row.slug">{{ row.name }}</option>
        </select></label
      >
      <div v-if="selected">
        <label
          >系统提示词<a-textarea
            v-model:value="prompt"
            :readonly="!editable || !granted('prompts', 'write')"
            :rows="10"
        /></label>
        <a-button @click="selectAgent(selected)">重新读取</a-button
        ><a-button v-if="editable && granted('prompts', 'write')" type="primary" @click="savePrompt"
          >保存提示词</a-button
        >
      </div>
      <p v-if="error" role="status">{{ error }}</p></template
    >
    <CallStats v-else-if="section === 'usage'" />
    <Feedback v-else-if="section === 'feedback'" />
    <template v-else-if="section === 'sandbox'"><Sandbox /><Environment /></template>
    <template v-else-if="section === 'settings'"
      ><BasicSettings /><OCRSettings /><WebSearchSettings
    /></template>
    <template v-else-if="section === 'jobs'"
      ><a-button @click="jobs.openDrawer()">查看后台作业</a-button><BackgroundJobsDrawer
    /></template>
    <template v-else-if="section === 'sessions' || section === 'evaluation'">
      <p v-if="error">{{ error }}</p>
      <a-list :data-source="rows"
        ><template #renderItem="{ item }"
          ><a-list-item>
            <a-button type="link" @click="open(item)">{{
              item.title || item.name || item.thread_id
            }}</a-button>
            <span v-if="section === 'sessions'"
              >{{ item.username }} · {{ item.agent_name }} · {{ item.status }}</span
            >
          </a-list-item></template
        ></a-list
      >
      <a-pagination
        v-if="section === 'sessions'"
        :current="offset / 25 + 1"
        :page-size="25"
        :total="total"
        :show-size-changer="false"
        @change="(n) => read((n - 1) * 25)"
      />
      <article v-if="detail">
        <h3>{{ detail.title }}</h3>
        <p v-for="(msg, i) in detail.messages" :key="i">{{ msg.role }} · {{ msg.content }}</p>
      </article>
    </template>
  </section>
</template>
<style scoped>
.hosted-panel {
  min-height: 60vh;
  padding: 16px;
}
</style>
