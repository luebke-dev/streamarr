import { useRoute, useRouter } from 'vue-router'

// Fragments stay out of request URLs. Drop them from the address bar as well.
export function useEmailLinkToken() {
  const route = useRoute()
  const router = useRouter()
  const token = new URLSearchParams(route.hash.slice(1)).get('token')
  if (route.hash) void router.replace({ path: route.path, hash: '' })
  return token || ''
}
