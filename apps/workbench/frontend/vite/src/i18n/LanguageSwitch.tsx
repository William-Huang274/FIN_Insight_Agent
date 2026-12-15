import { Languages } from 'lucide-react'
import { english } from './locale'
import './language.css'

export function LanguageSwitch() {
  function change() {
    const url = new URL(window.location.href)
    url.searchParams.set('lang', english ? 'zh-CN' : 'en')
    // This is an explicit document navigation. Editors retain their native
    // beforeunload protections, and no project form is submitted.
    window.location.assign(url)
  }
  const hint = english ? 'Switch to Chinese · reload this page' : '切换到英文并重新加载当前页面'
  return <button type="button" className="fin-language" aria-label={english ? '简体中文' : 'English'}
    title={hint} onClick={change} lang={english ? 'zh-CN' : 'en'}>
    <Languages size={16} aria-hidden="true"/>{english ? '简体中文' : 'English'}
  </button>
}
