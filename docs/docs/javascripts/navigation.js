// Material opens each level of the mobile drawer in a separate panel.
// Follow its checkbox state so keyboard focus stays in the visible panel.
(() => {
  const drawer = document.querySelector('[data-md-toggle="drawer"]')
  const trigger = document.querySelector('.md-header label[for="__drawer"]')
  const menu = document.querySelector('.md-nav--primary')
  if (!drawer || !trigger || !menu) return

  const narrow = matchMedia('(max-width: 76.234375em)')
  const outside = document.querySelectorAll(
    '.md-header, .md-content, .md-footer, .md-top, .md-sidebar--secondary, [data-md-component="skip"]'
  )
  const links = menu.querySelectorAll('a, label[for]')
  function sync() {
    const open = narrow.matches && drawer.checked
    const levels = menu.querySelectorAll('.md-nav__toggle:checked ~ .md-nav')
    const panel = levels[levels.length - 1] || menu
    for (const element of outside) element.inert = open
    for (const link of links) link.inert = open && link.closest('nav') !== panel
    if (!open) return

    const title = panel.querySelector(':scope > .md-nav__title')
    if (title) {
      title.tabIndex = 0
      title.focus({ preventScroll: true })
    }
  }

  drawer.addEventListener('change', () => {
    sync()
    if (!drawer.checked && narrow.matches) trigger.focus({ preventScroll: true })
  })
  narrow.addEventListener('change', sync)
  menu.addEventListener('change', sync)
  document.addEventListener('keydown', event => {
    if (!narrow.matches || event.defaultPrevented) return
    if (event.key === 'Escape' && drawer.checked) {
      event.preventDefault()
      drawer.click()
    } else if (event.key === ' ' && event.target instanceof HTMLLabelElement &&
        (event.target === trigger || menu.contains(event.target))) {
      event.preventDefault()
      event.target.click()
    }
  })
  sync()
})()
