// Library roots are container paths. The API also rejects the filesystem root.
export function isLibraryPath(path) {
  if (!path?.startsWith('/') || path.includes('\0')) return false
  const parts = path.split('/')
  return !parts.includes('..') && parts.some((part) => part && part !== '.')
}
