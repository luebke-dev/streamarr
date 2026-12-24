// Device and list selectors require all matching entries. Fix the upper bound
// on the first response so a growing catalogue cannot prolong this read.
export async function collectPages(readPage, current = () => true) {
  const rows = []
  let limit
  for (let page = 1; current(); page++) {
    const { items, total } = await readPage(page)
    limit = Math.min(limit ?? total, total)
    rows.push(...items)
    if (!items.length || !(rows.length < limit)) break
  }
  return rows
}
