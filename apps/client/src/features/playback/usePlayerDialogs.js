import { watch, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { Dialog, Notify } from 'quasar'
import PartyDialog from 'src/features/parties/PartyDialog.vue'
import HandoffDialog from 'src/features/remote-control/HandoffDialog.vue'
import { isDesktopApp } from 'src/platform/runtime'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { logger } from 'src/shared/utils/logger'

export function usePlayerDialogs({
  uuid,
  status,
  contentType,
  nativeSurfaceRequested,
  localOnly,
  partyStore,
  position,
  goBack,
}) {
  const { t } = useI18n()
  // Media3 stays attached while the WebView presents either player dialog.
  let nativeDialog = null
  let openingDialog = false
  let playerDisposed = false
  let revision = 0
  watch(
    [uuid, status],
    () => {
      revision++
      nativeDialog?.hide()
    },
    { flush: 'sync' },
  )
  onBeforeUnmount(() => {
    playerDisposed = true
    nativeDialog?.hide()
  })
  async function openPlayerDialog(transfer) {
    if (status.value !== 'native-streaming' && (transfer || status.value !== 'streamable')) return
    if (!transfer && localOnly()) return
    if (transfer && (localOnly() || partyStore.isInParty)) {
      const key = localOnly() ? 'transferOffline' : 'transferParty'
      Notify.create({ message: t('playPage.nativePlayback.' + key) })
      return
    }
    const mediaId = uuid.value
    const options = transfer
      ? {
          component: HandoffDialog,
          componentProps: { guid: mediaId, position },
        }
      : {
          component: PartyDialog,
          componentProps: { mediaId, mediaType: contentType.value, fromPlayer: true },
        }
    if ((await presentPlayerDialog(options)) && transfer) goBack()
  }

  async function presentPlayerDialog(options) {
    if (openingDialog || playerDisposed) return false
    const player = getNativePlayer()
    const surface = status.value === 'native-streaming' && !isDesktopApp()
    if (surface && (!player?.partyDialog || !nativeSurfaceRequested.value)) return false
    openingDialog = true
    let accepted = false
    const version = revision
    try {
      if (surface) {
        document.body.classList.add('streamarr-player-party')
        await player.partyDialog(true)
      }
      if (playerDisposed || version !== revision) return false
      await new Promise((resolve) => {
        nativeDialog = Dialog.create(options)
        nativeDialog
          .onOk(() => {
            accepted = true
          })
          .onDismiss(resolve)
      })
    } catch (error) {
      logger.warn('Player dialog unavailable', error)
    } finally {
      try {
        if (surface) await player.partyDialog(false)
      } catch (error) {
        logger.warn('Could not restore native player surface', error)
        accepted = false
      } finally {
        document.body.classList.remove('streamarr-player-party')
        nativeDialog = null
        openingDialog = false
      }
    }
    return accepted && !playerDisposed && version === revision
  }

  return {
    openPlayerDialog,
    presentPlayerDialog,
    dialogBusy: () => openingDialog || playerDisposed,
  }
}
