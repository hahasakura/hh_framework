import { useEffect } from 'react'
import { DesignPage } from './DesignPage'
import './design.css'

export default function DesignRoute() {
  // 仅在对照模式复现原 PNG 右侧的截断；常规入口根据窗口宽度排版。
  useEffect(() => {
    const query = window.location.hash.split('?')[1] ?? ''
    document.body.classList.toggle('reference-frame', new URLSearchParams(query).has('frame'))
    return () => document.body.classList.remove('reference-frame')
  }, [])
  return <DesignPage />
}
