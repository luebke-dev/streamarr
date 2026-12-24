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
  // Returns a URL that streams a rendered preview image when used as
  // an <img src=…>. The axios boot already attaches auth headers via
  // interceptor, but image elements can't carry them — streamarr's auth
  // also supports a cookie token, so the same-origin <img> works.
  return `/api/overlays/preview/${mediaGuid}?target=${encodeURIComponent(target)}`
}

export async function rerenderOverlayTemplate(guid) {
  const { data } = await api.post(`${BASE}/${guid}/rerender`)
  return data
}
