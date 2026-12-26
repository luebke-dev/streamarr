import { adminResource } from 'src/features/admin/common/adminResource'
import { api } from 'src/shared/api/client'

const BASE = '/api/overlays'

export const {
  list: listOverlayTemplates,
  create: createOverlayTemplate,
  update: updateOverlayTemplate,
  remove: deleteOverlayTemplate,
} = adminResource(BASE)

export function overlayPreviewUrl(mediaGuid, target = 'POSTER') {
  return `/api/overlays/preview/${mediaGuid}?target=${encodeURIComponent(target)}`
}

export async function rerenderOverlayTemplate(guid) {
  const { data } = await api.post(`${BASE}/${guid}/rerender`)
  return data
}
