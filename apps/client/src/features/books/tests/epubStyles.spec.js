import { expect, it, vi } from 'vitest'
import { registerEpubStyles } from 'src/features/books/epubStyles'

function openBook(getText) {
  const before = vi.fn()
  const after = vi.fn()
  const book = {
    spine: { hooks: { content: { register: before } } },
    archive: { getText },
    resolve: (name) => '/epub/' + name,
    resources: {
      urls: ['images/cover.jpg', 'css/print.css', 'css/main.css'],
      cssUrls: ['css/print.css', 'css/main.css'],
      relativeTo: () => ['../images/cover.jpg', '../css/print.css', '../css/main.css'],
      substitute: (text) => text.replace('../images/cover.jpg', 'blob:cover'),
    },
  }
  registerEpubStyles(book, { hooks: { content: { register: after } } })
  return async (html) => {
    // Keep links detached so the test cannot load a stylesheet over the network.
    const template = document.createElement('template')
    template.innerHTML = html
    const doc = template.content
    doc.createElement = (tag) => document.createElement(tag)
    before.mock.calls[0][0](doc, { url: '/epub/text/chapter.xhtml' })
    await after.mock.calls[0][0]({ document: doc })
    return doc
  }
}

it('resolves book styles and their assets once, preserving order and media inside the chapter', async () => {
  const read = vi.fn(async (path) =>
    path.endsWith('print.css')
      ? 'h2 { color: black }'
      : 'p { background: url(../images/cover.jpg) }',
  )
  const render = openBook(read)
  const head = `
    <link rel="stylesheet" media="print" href="../css/print.css">
    <link rel="stylesheet" href="../css/main.css">
  `
  for (const chapter of [await render(head), await render(head)]) {
    const sheets = chapter.querySelectorAll('style')
    expect(sheets).toHaveLength(2)
    expect(sheets[0].media).toBe('print')
    expect(sheets[1].textContent).toContain('url(blob:cover)')
  }
  expect(read.mock.calls).toEqual([['/epub/css/print.css'], ['/epub/css/main.css']])
})

it('ignores non-CSS resources and tolerates missing styles without interpreting markup', async () => {
  const read = vi
    .fn()
    .mockRejectedValueOnce(new Error('Missing'))
    .mockResolvedValueOnce('/* </style><b>text</b> */')
  const chapter = await openBook(read)(`
    <link rel="stylesheet" href="../css/print.css">
    <link rel="stylesheet" href="../images/cover.jpg">
    <link rel="stylesheet" href="https://example.org/style.css">
    <link rel="stylesheet" href="../css/main.css">
  `)
  expect(read).toHaveBeenCalledTimes(2)
  expect(chapter.querySelector('style').textContent).toContain('<b>text</b>')
  expect(chapter.querySelector('b')).toBeNull()
})
