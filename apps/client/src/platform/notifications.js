import { isAndroidApp, isDesktopApp } from 'src/platform/runtime'
import { nativePlugin } from 'src/platform/android/plugin'

export async function nativeNotice(title, body, options = {}) {
  const text = { title: String(title).slice(0, 255), body: String(body).slice(0, 2000) }
  if (isAndroidApp()) {
    await nativePlugin().notifyInbox({
      ...text,
      id: options.id,
      ...(options.topic ? { topic: options.topic, owner: options.owner } : {}),
    })
    return null
  }
  if (!isDesktopApp()) throw new Error('No native notification service')
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke('notify_native', { ...text, join: options.join, takeover: options.takeover })
}
