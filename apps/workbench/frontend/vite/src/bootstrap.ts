import { english, prepareLanguage } from './i18n/locale'

// Resolve the locale before modules create static menu and chart labels.
// Do not translate existing DOM nodes or observe edits to project data.
async function start() {
  // Only the browser loads translations. The headless workbook runner
  // shares the formatting function but never needs a language pack.
  prepareLanguage(english ? (await import('./i18n/en.json')).default : {})
  await import('./main')
}

start().catch(() => {
  const root = document.getElementById('root')
  if (!root || root.hasChildNodes()) return
  const retry = document.createElement('button')
  retry.textContent = english ? 'Could not load FinSight. Reload' : '工作台加载失败，重新加载'
  retry.onclick = () => window.location.reload()
  root.append(retry)
})
