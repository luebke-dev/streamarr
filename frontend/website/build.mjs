// Static Quasar storefront. Both routes render without JavaScript and hydrate independently of the media client.
import { build, createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { quasar } from '@quasar/vite-plugin'
import { renderToString } from 'vue/server-renderer'
import { mkdir, writeFile, readFile } from 'node:fs/promises'
import { gzipSync } from 'node:zlib'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'

const root = fileURLToPath(new URL('.', import.meta.url))
const out = resolve(root, '../../docs/site')
const base = 'https://streamarr.luebke.dev/'
const image = base + 'assets/social-preview.png'
const routes = [
  {
    path: '',
    title: 'Streamarr · Self-hosted media server and game streaming',
    description:
      'Self-host movies, TV, music, books and audiobooks with Streamarr. Stream games from one GPU to multiple players, download on demand and automate your library.',
  },
  {
    path: 'link/',
    title: 'Streamarr Link',
    description:
      'Reach your library over HTTPS, relay games and back up your settings without uploading media. Explore the free pilot and planned pricing.',
  },
]
const config = () => ({
  root,
  configFile: false,
  publicDir: false,
  plugins: [vue({ template: { transformAssetUrls: false } })],
})
const bundle = await build({
  ...config(),
  plugins: [...config().plugins, quasar({ sassVariables: false })],
  build: {
    outDir: out,
    emptyOutDir: false,
    assetsDir: 'product',
    cssCodeSplit: false,
    rollupOptions: { input: resolve(root, 'app.js') },
  },
})
const script = bundle.output.find((item) => item.isEntry).fileName
const style = bundle.output.find((item) => item.fileName.endsWith('.css')).fileName
const renderer = await createServer({
  ...config(),
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
try {
  const { app } = await renderer.ssrLoadModule('/app.js')
  for (const { path, title, description } of routes) {
    const ctx = { req: { headers: {} } }
    const link = Boolean(path)
    const html = await renderToString(app(link, ctx), ctx)
    const url = base + path
    const schema = {
      '@context': 'https://schema.org',
      '@graph': [
        { '@type': 'WebSite', name: 'Streamarr', url: base },
        {
          '@type': 'SoftwareApplication',
          name: 'Streamarr',
          url: base,
          description,
          applicationCategory: 'MultimediaApplication',
          operatingSystem: 'Linux',
          installUrl: base + 'getting-started/installation/',
          image,
          screenshot: base + 'assets/screenshots/home.jpg',
          sameAs: 'https://github.com/luebke-dev/streamarr',
          featureList: [
            'Media streaming',
            'Simultaneous game streams',
            'On-demand downloads',
            'Library automation',
            'Watch parties',
          ],
        },
      ],
    }
    const tags = {
      'og:title': title,
      'og:description': description,
      'og:url': url,
      'og:type': 'website',
      'og:locale': 'en_US',
      'og:site_name': 'Streamarr',
      'og:image': image,
      'og:image:width': '1280',
      'og:image:height': '640',
      'og:image:type': 'image/png',
      'og:image:alt': 'Streamarr home screen and mobile game library',
      'twitter:title': title,
      'twitter:description': description,
      'twitter:image': image,
      'twitter:card': 'summary_large_image',
      'twitter:image:alt': 'Streamarr home screen and mobile game library',
      description,
      robots: 'max-image-preview:large',
    }
    await mkdir(resolve(out, path), { recursive: true })
    await writeFile(
      resolve(out, path, 'index.html'),
      `<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title}</title>
<link rel="canonical" href="${url}">
<link rel="icon" href="/assets/favicon.ico">
${Object.entries(tags)
  .map(([k, v]) => `<meta ${k.startsWith('og:') ? 'property' : 'name'}="${k}" content="${v}">`)
  .join('\n')}
${link ? '' : `<script type="application/ld+json">${JSON.stringify(schema)}</script>`}
<link rel="stylesheet" href="/${style}">
<script type="module" src="/${script}"></script>
</head><body class="${link ? 'link-page' : 'home-page'}"><div id="site">${html}</div></body></html>`,
    )
  }
} finally {
  await renderer.close()
}

const map = resolve(out, 'sitemap.xml')
let xml = await readFile(map, 'utf8')
for (const { path } of routes) {
  const loc = `<loc>${base}${path}</loc>`
  if (!xml.includes(loc)) xml = xml.replace('</urlset>', `  <url>${loc}</url>\n</urlset>`)
}
await writeFile(map, xml)
await writeFile(map + '.gz', gzipSync(xml))
