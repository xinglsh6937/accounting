import { createRouter, createWebHashHistory } from 'vue-router'
import OverviewView from './pages/OverviewView.vue'
import AccountsView from './pages/AccountsView.vue'
import TransactionsView from './pages/TransactionsView.vue'
import StatsView from './pages/StatsView.vue'
import ImportView from './pages/ImportView.vue'
import ConfigView from './pages/ConfigView.vue'

export default createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', redirect: '/overview' },
    { path: '/overview', component: OverviewView, name: '总览' },
    { path: '/transactions', component: TransactionsView, name: '流水' },
    { path: '/accounts', component: AccountsView, name: '账户' },
    { path: '/stats', component: StatsView, name: '统计' },
    { path: '/import', component: ImportView, name: '导入' },
    { path: '/config', component: ConfigView, name: '配置' },
  ],
})
