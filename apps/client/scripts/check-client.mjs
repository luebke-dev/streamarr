// Complement the cross-language line checker with whole JS function bodies.
// Use tokens so comments and formatting do not matter, but string contents do.
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { clientArchitecture } from './client-architecture.mjs'
import { AST, parse } from 'vue-eslint-parser'

const files = execFileSync(
  'git',
  ['ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', 'src', 'test'],
  { encoding: 'utf8' },
)
  .split('\0')
  .filter((file) => /\.(js|vue|ts)$/.test(file) && existsSync(file))
const modules = new Set(
  files.filter(
    (file) => file.startsWith('src/') && !file.endsWith('.ts') && !file.includes('/tests/'),
  ),
)
const architecture = clientArchitecture(modules)
const names = new Map()
const exports = new Map()
const bodies = new Map()
const issues = []

for (const file of files) {
  const source = readFileSync(file, 'utf8')
  // Include tests, template bindings, namespace access and string-based lookups.
  for (const name of source.match(/[\w$]+/g) || []) names.set(name, (names.get(name) || 0) + 1)
  if (!modules.has(file)) continue
  const tree = parse(source, {
    filePath: file,
    ecmaVersion: 'latest',
    sourceType: 'module',
    range: true,
    loc: true,
    tokens: true,
  })
  for (const statement of tree.body) {
    const fn = statement.declaration
    if (
      statement.type === 'ExportNamedDeclaration' &&
      fn?.type === 'FunctionDeclaration' &&
      file.endsWith('.js') &&
      !file.startsWith('src/boot/')
    ) {
      exports.set(fn.id.name, file + ':' + fn.loc.start.line)
    }
  }
  AST.traverseNodes(tree, {
    enterNode(node) {
      architecture.inspect(file, node)
      if (
        !['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression'].includes(
          node.type,
        ) ||
        node.body.type !== 'BlockStatement'
      )
        return
      const [start, end] = node.body.range
      if (end - start < 60) return
      const tokens = tree.tokens.filter((t) => t.range[0] >= start && t.range[1] <= end)
      if (tokens.length < 22) return
      const key = JSON.stringify(tokens.map((t) => t.value))
      const here = file + ':' + node.loc.start.line
      if (bodies.has(key)) issues.push(here + ' repeats function body from ' + bodies.get(key))
      else bodies.set(key, here)
    },
    leaveNode() {},
  })
}

for (const [name, where] of exports) {
  if (names.get(name) === 1) issues.push(where + ' unreferenced export ' + name)
}
issues.push(...architecture.problems())
if (issues.length) {
  console.error(issues.join('\n'))
  process.exitCode = 1
}
