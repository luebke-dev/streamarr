// epub.js turns linked stylesheets into blob URLs. Our app's style-src blocks
// those URLs. Read packaged styles from the book and keep them in its iframe.
export function registerEpubStyles(book, rendition) {
  const { archive, resources } = book
  if (!archive || !resources?.cssUrls?.length) return
  const cache = new Map()

  book.spine.hooks.content.register((doc, section) => {
    const links = doc.querySelectorAll('link[rel="stylesheet"][href]:not([disabled])')
    if (!links.length) return
    const paths = resources.relativeTo(section.url)
    for (const link of links) {
      const path = link.getAttribute('href').replace(/^\.\//, '')
      const file = resources.urls[paths.indexOf(path)]
      const index = resources.cssUrls.indexOf(file)
      if (index < 0) continue
      link.removeAttribute('href')
      link.setAttribute('data-book-css', String(index))
    }
  })

  rendition.hooks.content.register(async ({ document: doc }) => {
    const links = doc.querySelectorAll('link[data-book-css]:not([href])')
    for (const link of links) {
      const file = resources.cssUrls?.[Number(link.getAttribute('data-book-css'))]
      if (!file) continue
      if (!cache.has(file)) {
        const path = book.resolve(file)
        const sheet = Promise.resolve()
          .then(() => archive.getText(path))
          .then((text) => text && resources.substitute(text, path))
          .catch(() => null)
        cache.set(file, sheet)
      }
      const css = await cache.get(file)
      if (!css) continue
      // Apply after parsing the chapter so CSS is never interpreted as HTML.
      const style = doc.createElement('style')
      style.media = link.media
      style.textContent = css
      link.replaceWith(style)
    }
  })
}
