import { describe, expect, it } from 'vitest'
import { AST, parse } from 'vue-eslint-parser'
import { clientArchitecture } from '../../scripts/client-architecture.mjs'

function check(sources) {
  const graph = clientArchitecture(Object.keys(sources))
  for (const [file, source] of Object.entries(sources)) {
    const tree = parse(source, { filePath: file, ecmaVersion: 'latest', sourceType: 'module' })
    AST.traverseNodes(tree, {
      enterNode: (node) => graph.inspect(file, node),
      leaveNode() {},
    })
  }
  return graph.problems()
}

describe('client module boundaries', () => {
  it('counts route imports and workers as reachable without creating static cycles', () => {
    expect(
      check({
        'src/router/index.js': "import('src/features/books/Page.vue')",
        'src/features/books/Page.vue': "<script setup>import './book'</script>",
        'src/features/books/book.js':
          "import('./Page.vue'); new Worker(new URL('./comic.worker.js', import.meta.url))",
        'src/features/books/comic.worker.js': "import 'external/reader.wasm?url'",
      }),
    ).toEqual([])
  })

  it('reports the concrete cycle, including re-exports and relative paths', () => {
    expect(
      check({
        'src/boot/start.js': "import 'src/shared/api'",
        'src/shared/api.js': "export * from './session'",
        'src/shared/session.js': "import './api.js'",
      }),
    ).toEqual([
      'Static import cycle: src/shared/api.js -> src/shared/session.js -> src/shared/api.js',
    ])
  })

  it('catches forbidden edges even in lazy imports, stale paths and orphan modules', () => {
    const errors = check({
      'src/boot/start.js': "import 'src/shared/api'",
      'src/shared/api.js': "import('../features/games'); import './missing'",
      'src/features/games.js':
        "import 'boot/start'; import '@tauri-apps/api/core'; window.Capacitor",
      'src/components/obsolete.js': '',
    }).join('\n')
    expect(errors).toContain('must not import feature code')
    expect(errors).toContain('must not depend on the Quasar entry layer')
    expect(errors).toContain('must access native APIs through src/platform')
    expect(errors).toContain('cannot resolve ./missing')
    expect(errors).toContain('obsolete.js is unreachable')
    expect(errors).toContain('must live under features')
  })
})
