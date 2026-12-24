import { invoke } from '@tauri-apps/api/core'

export const previewReport = () => invoke('report_preview')
export const submitReport = () => invoke('report_problem')

export async function logFrontendError(level, message) {
  await invoke('frontend_log', { level, message: String(message).slice(0, 2000) })
}
