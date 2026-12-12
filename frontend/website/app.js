import { createSSRApp } from 'vue'
import { Quasar, QDialog, QBtn, TouchSwipe } from 'quasar'
import 'quasar/dist/quasar.prod.css'
import './home.css'
import Site from './ProductSite.vue'

export function app(link, context) {
  const instance = createSSRApp(Site, { link })
  instance.use(Quasar, { components: { QDialog, QBtn }, directives: { TouchSwipe } }, context)
  return instance
}
if (!import.meta.env.SSR) {
  app(document.body.classList.contains('link-page')).mount('#site')
}
