import { colors, Dark, getCssVar, setCssVar } from 'quasar'
import { libraries, libraryColors } from './libraryColors'

const STYLE_ID = 'streamarr-branding-css'
const THEME_CLASS_PREFIX = 'streamarr-theme-'

export const themeRoles = ['primary', 'secondary', 'accent']
export const colorRoles = [...themeRoles, ...libraries]

export function isOpaqueHex(value) {
  return typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value)
}

export function accountColors(values) {
  return Object.fromEntries(
    colorRoles
      .filter((role) => isOpaqueHex(values?.[role]))
      .map((role) => [role, values[role].toUpperCase()]),
  )
}

// Read the actual server theme, including custom CSS, before applying a personal palette.
export function themeColors() {
  return Object.fromEntries(
    themeRoles.map((role) => {
      const value = getCssVar(role) || getCssVar(role, document.documentElement)
      if (isOpaqueHex(value)) return [role, value.toUpperCase()]
      const swatch = document.createElement('span')
      swatch.style.color = `var(--q-${role})`
      document.body.appendChild(swatch)
      const rgb = getComputedStyle(swatch).color
      swatch.remove()
      return [role, colors.rgbToHex(colors.textToRgb(rgb)).slice(0, 7).toUpperCase()]
    }),
  )
}

// Scope the override to body so Quasar portals inherit it too. Preserve inline server
// values as well as the absence of an inline value (inherit from the stylesheet).
export function applyAccountColors(values) {
  const { style, classList } = document.body
  const previous = new Map()
  const set = (name, value) => {
    previous.set(name, [style.getPropertyValue(name), style.getPropertyPriority(name)])
    style.setProperty(name, value)
  }
  const palette = accountColors(values)
  for (const [role, value] of Object.entries(palette)) {
    const luminosity = colors.luminosity(value)
    const ink = luminosity > 0.179 ? '#000' : '#fff'
    if (Object.hasOwn(libraryColors, role)) {
      set(`--streamarr-library-${role}`, value)
      set(`--streamarr-on-library-${role}`, ink)
      continue
    }
    set(`--q-${role}`, value)
    set(`--streamarr-on-${role}`, ink)
    set(`--streamarr-${role}-ink`, luminosity < 0.34 ? colors.lighten(value, 62) : value)
    classList.add(`account-${role}`)
  }
  return () => {
    for (const [name, [value, priority]] of previous) {
      if (value) style.setProperty(name, value, priority)
      else style.removeProperty(name)
    }
    for (const role of themeRoles) if (palette[role]) classList.remove(`account-${role}`)
  }
}

function safeToken(value) {
  return String(value || '')
    .trim()
    .replace(/[^A-Za-z0-9_-]/g, '-')
}

function setStyleContent(cssText) {
  let style = document.getElementById(STYLE_ID)
  if (!style) {
    style = document.createElement('style')
    style.id = STYLE_ID
    document.head.appendChild(style)
  }
  style.textContent = cssText || ''
}

function clearThemeClasses() {
  for (const className of Array.from(document.body.classList)) {
    if (className.startsWith(THEME_CLASS_PREFIX)) {
      document.body.classList.remove(className)
    }
  }
}

function applyThemeVariables(theme) {
  const rootStyle = document.documentElement.style

  for (const [name, value] of Object.entries(theme?.colors || {})) {
    if (!name || !value) continue
    const token = safeToken(name)
    setCssVar(token, value)
    rootStyle.setProperty(`--q-${token}`, String(value))
  }

  for (const [name, value] of Object.entries(theme?.variables || {})) {
    if (!name || value == null) continue
    const cssVariable = String(name).startsWith('--')
      ? String(name)
      : `--streamarr-${safeToken(name)}`
    rootStyle.setProperty(cssVariable, String(value))
  }
}

export function applyBranding(configuration, theme) {
  clearThemeClasses()
  document.body.classList.add(
    theme?.id ? `${THEME_CLASS_PREFIX}${safeToken(theme.id)}` : 'streamarr-theme-default',
  )

  if (typeof theme?.dark === 'boolean') {
    Dark.set(theme.dark)
  }

  applyThemeVariables(theme)
  setStyleContent([configuration?.custom_css, theme?.custom_css].filter(Boolean).join('\n\n'))
}
