import { english, prepareLanguage } from './i18n/locale'

// Resolve the locale before modules create static menu and chart labels.
// Do not translate existing DOM nodes or observe edits to project data.
prepareLanguage().then(() => import('./main')).catch(() => {
  const root = document.getElementById('root')
  if (!root || root.hasChildNodes()) return
  const retry = document.createElement('button')
  retry.textContent = english ? 'Could not load FinSight. Reload' : '工作台加载失败，重新加载'
  retry.onclick = () => window.location.reload()
  root.append(retry)
})
