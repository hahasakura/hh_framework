import React from 'react'
import { App as AntApp } from 'antd'

// 统一从 App.useApp() 获取上下文感知的 notification/modal，避免静态反馈 API 丢失 ConfigProvider 主题与 locale。
export type FeedbackApi = Pick<ReturnType<typeof AntApp.useApp>, 'notification' | 'modal'>

export const FeedbackContext = React.createContext<FeedbackApi | null>(null)

export function useFeedback(): FeedbackApi {
  const ctx = React.useContext(FeedbackContext)
  if (!ctx) throw new Error('FeedbackContext 必须在 App 内使用')
  return ctx
}
