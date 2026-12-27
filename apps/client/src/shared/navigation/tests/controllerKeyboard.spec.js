import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { QBtn } from 'quasar'
import ControllerKeyboard from '../ControllerKeyboard.vue'
import { textField } from '../tvNavigation'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

let wrapper
function render(type = 'text', value = '', maxLength) {
  const parent = document.body.appendChild(document.createElement('label'))
  parent.className = 'q-input q-field'
  const field = parent.appendChild(
    document.createElement(type === 'textarea' ? 'textarea' : 'input'),
  )
  if (type !== 'textarea') field.type = type
  if (maxLength != null) field.maxLength = maxLength
  field.value = value
  expect(textField(parent)).toBe(field)
  const input = vi.fn()
  const change = vi.fn()
  field.addEventListener('input', input)
  field.addEventListener('change', change)
  wrapper = mount(ControllerKeyboard, {
    props: { request: { field } },
    global: {
      components: { QBtn },
      stubs: {
        QDialog: { template: '<div><slot /></div>' },
        QCard: { template: '<div><slot /></div>' },
      },
    },
  })
  const press = (selector) => wrapper.get(selector).trigger('click')
  const insert = (index = 0) => press('[data-couch-item="keyboard-' + index + '"]')
  const apply = () => press('[data-tv-action="menu"]')
  return { field, input, change, insert, apply, press }
}

afterEach(() => {
  wrapper.unmount()
  document.body.replaceChildren()
})

describe('controller text input', () => {
  it('masks a password and discards unconfirmed edits', async () => {
    const { field, input, change, insert, press } = render('password')
    await insert()
    await press('[data-tv-action="search"]')
    await insert(1)
    expect(wrapper.get('input').attributes('type')).toBe('password')
    expect(wrapper.get('input').element.value).toBe('aB')
    expect(wrapper.text()).not.toContain('aB')
    await press('[aria-label="couch.back"]')
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(field.value).toBe('')
    expect(input).not.toHaveBeenCalled()
    expect(change).not.toHaveBeenCalled()
  })

  it('supports selection replacement, deletion and the original maxlength', async () => {
    const { field, insert, apply, press, input, change } = render('email', 'ab', 2)
    const preview = wrapper.get('input').element
    await insert(2)
    expect(preview.value).toBe('ab')
    preview.setSelectionRange(0, 1)
    await insert(2)
    expect(preview.value).toBe('cb')
    await press('[data-tv-action="play"]')
    expect(preview.value).toBe('b')
    await apply()
    expect(field.value).toBe('b')
    expect(input).toHaveBeenCalledOnce()
    expect(change).toHaveBeenCalledOnce()
  })

  it('accepts umlauts, punctuation and line breaks in a textarea', async () => {
    const { field, insert, press, apply } = render('textarea')
    await wrapper
      .findAll('button')
      .find((key) => key.text() === '@#?')
      .trigger('click')
    await insert()
    await press('[aria-label="couch.newline"]')
    await wrapper
      .findAll('button')
      .find((key) => key.text() === '@')
      .trigger('click')
    await apply()
    expect(field.value).toBe('ä\n@')
  })

  it('does not silently clear numeric fields on invalid input', async () => {
    const { field, insert, apply } = render('number', '42')
    await insert()
    expect(wrapper.get('[data-tv-action="menu"]').attributes('disabled')).toBeDefined()
    expect(field.value).toBe('42')
    await wrapper.get('input').setValue('-0.5')
    await apply()
    expect(field.value).toBe('-0.5')
  })

  it.each(['disabled', 'readOnly', 'removed'])('ignores a field that became %s', async (state) => {
    const { field, insert, apply, input } = render('text', 'before')
    await insert()
    if (state === 'removed') field.remove()
    else field[state] = true
    await apply()
    expect(field.value).toBe('before')
    expect(input).not.toHaveBeenCalled()
  })
})
