import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import FilingWorkbench from '@/views/FilingWorkbench.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/completion-filing', name: 'completion-filing', component: FilingWorkbench },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
