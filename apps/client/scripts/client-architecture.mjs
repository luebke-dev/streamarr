import { posix as path } from 'node:path'

const frameworkRoot = /^src\/(?:App\.vue|boot\/[^/]+\.js|(?:router|stores)\/index\.js)$/
const frameworkLayer = /^src\/(?:App\.vue|boot\/|layouts\/|router\/|stores\/)/
const nativePackage = /^@(?:capacitor|tauri-apps)\//
const nativeGlobal = new Set(['Capacitor', '__TAURI__', '__TAURI_INTERNALS__'])

function resolveModule(file, specifier, modules) {
  const name = specifier.split('?')[0].replace(/^(boot|stores|layouts)\//, 'src/$1/')
  const base = name.startsWith('.') ? path.join(path.dirname(file), name) : name
  return [base, base + '.js', base + '.vue', base + '/index.js'].find((p) => modules.has(p))
}

// Eager edges must be acyclic. Lazy routes and workers still count for reachability.
function checkGraph(modules, issues) {
  const done = new Set()
  const stack = []
  function visit(file) {
    if (done.has(file)) return
    const cycle = stack.indexOf(file)
    if (cycle !== -1) {
      issues.add('Static import cycle: ' + [...stack.slice(cycle), file].join(' -> '))
      return
    }
    stack.push(file)
    for (const target of modules.get(file).eager) visit(target)
    stack.pop()
    done.add(file)
  }
  for (const file of modules.keys()) visit(file)

  const reachable = new Set([...modules.keys()].filter((file) => frameworkRoot.test(file)))
  for (const file of reachable) {
    const { eager, lazy } = modules.get(file)
    for (const target of eager) reachable.add(target)
    for (const target of lazy) reachable.add(target)
  }
  for (const file of modules.keys()) {
    if (!reachable.has(file)) issues.add(file + ' is unreachable from the client entry points')
  }
}

// Reuse the duplicate checker’s AST walk. Vite resolves external packages and
// assets during the build. Here we only need the application module graph.
export function clientArchitecture(files) {
  const issues = new Set()
  const modules = new Map()
  for (const file of files) {
    modules.set(file, { eager: new Set(), lazy: new Set() })
    if (!frameworkLayer.test(file) && !/^src\/(?:features|shared|platform|i18n)\//.test(file)) {
      issues.add(file + ' must live under features, shared or platform')
    }
  }

  function link(file, source, lazy) {
    if (typeof source !== 'string') return
    if (nativePackage.test(source) && !file.startsWith('src/platform/')) {
      issues.add(file + ' must access native APIs through src/platform')
    }
    const target = resolveModule(file, source, modules)
    if (!target) {
      if (
        /^(?:\.{1,2}|src|boot|stores|layouts)\//.test(source) &&
        (!path.extname(source) || /\.(?:js|vue)(?:\?|$)/.test(source))
      ) {
        issues.add(file + ' cannot resolve ' + source)
      }
      return
    }
    if (!frameworkLayer.test(file) && frameworkLayer.test(target)) {
      issues.add(file + ' must not depend on the Quasar entry layer ' + target)
    }
    if (/^src\/(shared|platform|i18n)\//.test(file) && target.startsWith('src/features/')) {
      issues.add(file + ' must not import feature code ' + target)
    }
    modules.get(file)[lazy ? 'lazy' : 'eager'].add(target)
  }

  function inspect(file, node) {
    switch (node.type) {
      case 'ImportDeclaration':
      case 'ExportNamedDeclaration':
      case 'ExportAllDeclaration':
        link(file, node.source?.value, false)
        break
      case 'ImportExpression':
        link(file, node.source.value, true)
        break
      case 'NewExpression':
        if (node.callee.name === 'URL' && node.arguments[1]?.object?.type === 'MetaProperty') {
          link(file, node.arguments[0]?.value, true)
        }
        break
      case 'MemberExpression':
        if (
          !file.startsWith('src/platform/') &&
          ['window', 'globalThis'].includes(node.object?.name) &&
          nativeGlobal.has(node.computed ? node.property.value : node.property.name)
        )
          issues.add(file + ' must access native APIs through src/platform')
        break
    }
  }

  return {
    inspect,
    problems() {
      checkGraph(modules, issues)
      return [...issues]
    },
  }
}
