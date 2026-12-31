// Configuration for your app
// https://v2.quasar.dev/quasar-cli-vite/quasar-config-file

import compression from 'compression'
import { defineConfig } from '#q-app/wrappers'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import { createRequire } from 'node:module'

const { version, description } = createRequire(import.meta.url)('./package.json')

export default defineConfig((ctx) => {
  const isTauri = Boolean(process.env.TAURI_ENV_PLATFORM)
  // Only the local Vite proxy needs the backend origin. Keep it out of the bundle.
  const remote = ctx.dev && process.env.STREAMARR_DEV_API
  const devApi = new URL(remote || 'http://localhost:8000')
  if (remote && (devApi.protocol !== 'https:' || devApi.username || devApi.password)) {
    throw new Error('STREAMARR_DEV_API requires an HTTPS origin without credentials')
  }

  // Packaged clients load their UI from a local origin. HTML audio and
  // video use the selected server directly, outside the Axios transport.
  const packaged = isTauri || ctx.mode.capacitor
  const mediaServers = packaged ? ' https:' : ''
  const devConnections = packaged ? '' : ' http: ws:'

  return {
    htmlVariables: { mediaServers, devConnections },
    // https://v2.quasar.dev/quasar-cli-vite/prefetch-feature
    // preFetch: true,

    // app boot file (/src/boot)
    // --> boot files are part of "main.js"
    // https://v2.quasar.dev/quasar-cli-vite/boot-files
    boot: ['i18n', 'frontendErrors', 'axios', 'branding', 'websocket', 'remoteControl', 'desktop'],

    // https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#css
    css: ['app.scss'],

    // https://github.com/quasarframework/quasar/tree/dev/extras
    extras: [
      // 'ionicons-v4',
      'mdi-v7',
      // 'fontawesome-v6',
      // 'eva-icons',
      // 'themify',
      // 'line-awesome',
      // 'roboto-font-latin-ext', // this or either 'roboto-font', NEVER both!

      // 'roboto-font', // optional, you are not bound to it
      // 'material-icons', // optional, you are not bound to it
    ],

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#build
    build: {
      target: {
        browser: ['es2022', 'firefox115', 'chrome115', 'safari14'],
        node: 'node20',
      },

      env: {
        STREAMARR_VERSION: version,
        STREAMARR_SLOGAN: description,
        STREAMARR_DISTRIBUTION: process.env.STREAMARR_DISTRIBUTION || 'standard',
      },
      vueRouterMode: isTauri ? 'hash' : 'history', // available values: 'hash', 'history'
      // vueRouterBase,
      // vueDevtools,
      // vueOptionsAPI: false,

      // rebuildCache: true, // rebuilds Vite/linter/etc cache on startup

      // publicPath: '/',
      // analyze: true,
      // env: {},
      // rawDefine: {}
      // ignorePublicFolder: true,
      // minify: false,
      // polyfillModulePreload: true,
      // distDir

      // Dev serves unbundled modules, including inline source maps. Keep the
      // phone preview lightweight and leave API, media and HMR traffic alone.
      extendViteConf(config) {
        if (!ctx.dev) return
        config.plugins.push({
          name: 'streamarr:dev-modules',
          enforce: 'pre',
          configureServer({ middlewares }) {
            const compress = compression({ level: 1 })
            for (const prefix of [
              '/src',
              '/node_modules',
              '/.quasar',
              '/@vite',
              '/@vite-plugin-checker-runtime',
            ]) {
              middlewares.use(prefix, compress)
            }
          },
        })
      },
      // viteVuePluginOptions: {},

      vitePlugins: [
        [
          '@intlify/unplugin-vue-i18n/vite',
          {
            // if you want to use Vue I18n Legacy API, you need to set `compositionOnly: false`
            // compositionOnly: false,

            // if you want to use named tokens in your Vue I18n messages, such as 'Hello {name}',
            // you need to set `runtimeOnly: false`
            // runtimeOnly: false,

            ssr: ctx.modeName === 'ssr',

            // you need to set i18n resource including paths !
            include: [join(dirname(fileURLToPath(import.meta.url)), 'src/i18n')],
          },
        ],

        [
          'vite-plugin-checker',
          {
            eslint: {
              lintCommand: 'eslint -c ./eslint.config.js "./src/**/*.{js,mjs,cjs,vue}"',
              useFlatConfig: true,
            },
          },
          { server: false },
        ],
      ],
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#devserver
    devServer: {
      // https: true,
      open: !isTauri && !process.env.CI,
      ...(remote && { host: '127.0.0.1' }),
      port: 9000,
      strictPort: true,
      proxy: {
        '^/api/(coordinator-ws|ws|integrations/events)(/|[?]|$)': {
          target: devApi.origin.replace(/^http/, 'ws'),
          ws: true,
          changeOrigin: true,
        },
        '/.well-known/oauth-': {
          target: devApi.origin,
          changeOrigin: true,
        },
        '/api': {
          target: devApi.origin,
          changeOrigin: true,
        },
      },
    },

    // https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#framework
    framework: {
      config: {
        dark: true,
      },

      iconSet: 'mdi-v7', // Quasar icon set
      lang: 'de-DE', // Quasar language pack

      // For special cases outside of where the auto-import strategy can have an impact
      // (like functional components as one of the examples),
      // you can manually specify Quasar components/directives to be available everywhere:
      //
      // components: [],
      // directives: [],

      // Quasar plugins
      plugins: ['AppFullscreen', 'Dialog', 'Notify'],
    },

    // animations: 'all', // --- includes all animations
    // https://v2.quasar.dev/options/animations
    animations: [],

    // https://v2.quasar.dev/quasar-cli-vite/quasar-config-file#sourcefiles
    // sourceFiles: {
    //   rootComponent: 'src/App.vue',
    //   router: 'src/router/index',
    //   store: 'src/store/index',
    //   pwaRegisterServiceWorker: 'src-pwa/register-service-worker',
    //   pwaServiceWorker: 'src-pwa/custom-service-worker',
    //   pwaManifestFile: 'src-pwa/manifest.json',
    //   bexManifestFile: 'src-bex/manifest.json
    // },

    // https://v2.quasar.dev/quasar-cli-vite/developing-ssr/configuring-ssr
    ssr: {
      prodPort: 3000, // The default port that the production server should use
      // (gets superseded if process.env.PORT is specified at runtime)

      middlewares: [
        'render', // keep this as last one
      ],

      // extendPackageJson (json) {},
      // extendSSRWebserverConf (esbuildConf) {},

      // manualStoreSerialization: true,
      // manualStoreSsrContextInjection: true,
      // manualStoreHydration: true,
      // manualPostHydrationTrigger: true,

      pwa: false,
      // pwaOfflineHtmlFilename: 'offline.html', // do NOT use index.html as name!

      // pwaExtendGenerateSWOptions (cfg) {},
      // pwaExtendInjectManifestOptions (cfg) {}
    },

    // https://v2.quasar.dev/quasar-cli-vite/developing-pwa/configuring-pwa
    pwa: {
      workboxMode: 'GenerateSW', // 'GenerateSW' or 'InjectManifest'
      // swFilename: 'sw.js',
      // manifestFilename: 'manifest.json',
      // extendManifestJson (json) {},
      // useCredentialsForManifestTag: true,
      // injectPwaMetaTags: false,
      // extendPWACustomSWConf (esbuildConf) {},
      // extendGenerateSWOptions (cfg) {},
      // extendInjectManifestOptions (cfg) {}
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-cordova-apps/configuring-cordova
    cordova: {
      // noIosLegacyBuildFlag: true, // uncomment only if you know what you are doing
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-capacitor-apps/configuring-capacitor
    capacitor: {
      hideSplashscreen: true,
    },

    // Full list of options: https://v2.quasar.dev/quasar-cli-vite/developing-browser-extensions/configuring-bex
    bex: {
      // extendBexScriptsConf (esbuildConf) {},
      // extendBexManifestJson (json) {},

      /**
       * The list of extra scripts (js/ts) not in your bex manifest that you want to
       * compile and use in your browser extension. Maybe dynamic use them?
       *
       * Each entry in the list should be a relative filename to /src-bex/
       *
       * @example [ 'my-script.ts', 'sub-folder/my-other-script.js' ]
       */
      extraScripts: [],
    },
  }
})
