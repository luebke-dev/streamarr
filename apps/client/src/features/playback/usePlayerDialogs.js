import { watch, onBeforeUnmount } from 'vue'
import { Dialog } from 'quasar'
import PartyDialog from 'src/features/parties/PartyDialog.vue'
import { logger } from 'src/shared/utils/logger'

export function usePlayerDialogs({ uuid, status, contentType, localOnly }) {
  let dialog = null
  let playerDisposed = false
  let revision = 0
  watch(
    [uuid, status],
    () => {
      revision++
      dialog?.hide()
    },
    { flush: 'sync' },
  )
  onBeforeUnmount(() => {
    playerDisposed = true
    dialog?.hide()
  })
  function openPartyDialog() {
    if (!['native-streaming', 'streamable'].includes(status.value) || localOnly()) return
    return presentPlayerDialog({
      component: PartyDialog,
      componentProps: { mediaId: uuid.value, mediaType: contentType.value, fromPlayer: true },
    })
  }

  async function presentPlayerDialog(options) {
    if (dialog || playerDisposed) return false
    let accepted = false
    const version = revision
    try {
      await new Promise((resolve) => {
        dialog = Dialog.create(options)
        dialog
          .onOk(() => {
            accepted = true
          })
          .onDismiss(resolve)
      })
    } catch (error) {
      logger.warn('Player dialog unavailable', error)
    } finally {
      dialog = null
    }
    return accepted && !playerDisposed && version === revision
  }

  return {
    openPartyDialog,
    presentPlayerDialog,
    dialogBusy: () => Boolean(dialog) || playerDisposed,
  }
}
