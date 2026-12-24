import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { runTask } from 'src/features/admin/system/systemAdminService'

export const libraryScanTask = 'scan_media_libraries'

export function scanErrorState(error) {
  return error === 'library_scan_already_running' ? 'scanBusy' : 'scanFailed'
}

export function useLibraryScan() {
  const router = useRouter()
  const scanning = ref(false)
  const scanFailed = ref(false)

  async function startScan({ replace = false } = {}) {
    if (scanning.value) return
    scanning.value = true
    scanFailed.value = false
    try {
      const { run_id } = await runTask(libraryScanTask)
      if (!run_id) throw new Error('Missing library scan ID')
      const route = { path: '/admin/tasks/scan/' + encodeURIComponent(run_id) }
      if (replace) await router.replace(route)
      else await router.push(route)
    } catch {
      scanFailed.value = true
    } finally {
      scanning.value = false
    }
  }

  return { scanning, scanFailed, startScan }
}
