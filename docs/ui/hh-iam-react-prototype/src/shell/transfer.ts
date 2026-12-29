import { initial, type State } from '../config/mockData'
import { type Site } from '../config/navigation'

// 仅同一标签页的站间跳转交接合成数据。普通直达或刷新仍从初始样本开始。
const tokenKey = 'hh.prototype.transfer'
function transferFile(key: string, state?: State) {
  return new Promise<State | undefined>((resolve, reject) => {
    const req = indexedDB.open('hh.prototype.handoff', 1)
    req.onupgradeneeded = () => req.result.createObjectStore('payload')
    req.onerror = () => reject(req.error)
    req.onsuccess = () => {
      const db = req.result
      const tx = db.transaction('payload', 'readwrite')
      const store = tx.objectStore('payload')
      const request = state ? store.put(state, key) : store.get(key)
      if (!state) store.delete(key)
      tx.oncomplete = () => {
        db.close()
        resolve(state ? undefined : (request.result as State))
      }
      tx.onabort = () => {
        db.close()
        reject(tx.error)
      }
    }
  })
}
export async function switchDocument(site: Site, path: string, s: State, replace: boolean) {
  const target = new URL('./' + site + '.html', location.href)
  target.hash = path === '/' ? '/overview' : path
  const key = crypto.randomUUID()
  const files = Object.values(s.spaces).some((w) => w.files.some((f) => f.file))
  if (files) await transferFile(key, s)
  sessionStorage.setItem(tokenKey, JSON.stringify({ site, key, inline: files ? null : s }))
  if (replace) location.replace(target.href)
  else location.assign(target.href)
}
export async function loadDemo(site: Site) {
  try {
    const value = sessionStorage.getItem(tokenKey)
    sessionStorage.removeItem(tokenKey)
    if (value) {
      const { key, inline, site: dest } = JSON.parse(value)
      const data = inline || (await transferFile(key))
      if (dest === site && data) return data as State
    }
  } catch {
    /* 浏览器不提供跨文档存储时使用合成数据 */
  }
  return initial()
}
