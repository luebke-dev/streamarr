import { ref, shallowRef, provide, inject, onMounted, onBeforeUnmount, watch } from 'vue'
import { useLayoutOptions } from './useLayoutOptions'
import { logger } from 'src/shared/utils/logger'
import {
  getPageLayout,
  createPageLayout,
  updateSectionsOrder,
  createPageLayoutSection,
  updatePageLayoutSection,
  deletePageLayoutSection,
} from 'src/features/admin/content/contentAdminService'

const LAYOUT_EDITOR_KEY = Symbol('layoutEditor')
const LAYOUT_TOOLBAR_KEY = Symbol('layoutToolbar')

export function provideLayoutToolbar() {
  const activeEditor = shallowRef(null)
  provide(LAYOUT_TOOLBAR_KEY, activeEditor)
  return activeEditor
}

export function useLayoutEditor() {
  const editMode = ref(false)
  const layoutExists = ref(false)
  const layoutGuid = ref(null)
  // Edits replace the array. Rendered items can contain entire catalog rows.
  const allSections = shallowRef([])
  const { genreOptions, listOptions, platformOptions, loadReferenceData } = useLayoutOptions()
  const saving = ref(false)

  // Dialog state
  const showConfigDialog = ref(false)
  const editingSection = ref(null)
  const savingSection = ref(false)
  const insertAtIndex = ref(null)

  function init(guid, sections) {
    layoutGuid.value = guid
    allSections.value = [...sections].sort((a, b) => a.order_index - b.order_index)
  }

  function toggleEditMode() {
    editMode.value = !editMode.value
  }

  watch(editMode, (active) => {
    if (active) loadReferenceData()
  })

  async function reloadLayout() {
    if (!layoutGuid.value) return
    try {
      const layout = await getPageLayout(layoutGuid.value)
      allSections.value = (layout.sections || []).sort((a, b) => a.order_index - b.order_index)
    } catch (error) {
      logger.error('Error reloading layout:', error)
    }
  }

  async function moveSection(index, direction) {
    const newIndex = index + direction
    if (newIndex < 0 || newIndex >= allSections.value.length) return

    const items = [...allSections.value]
    const [moved] = items.splice(index, 1)
    items.splice(newIndex, 0, moved)
    allSections.value = items

    try {
      await updateSectionsOrder(
        layoutGuid.value,
        items.map((s) => s.guid),
      )
      await reloadLayout()
    } catch (error) {
      logger.error('Error reordering sections:', error)
      await reloadLayout()
    }
  }

  async function openAddDialog(orderIndex) {
    await loadReferenceData()
    editingSection.value = null
    insertAtIndex.value = orderIndex
    showConfigDialog.value = true
  }

  async function openEditDialog(section) {
    await loadReferenceData()
    editingSection.value = section
    showConfigDialog.value = true
  }

  async function saveSection(payload) {
    savingSection.value = true
    try {
      if (editingSection.value) {
        await updatePageLayoutSection(layoutGuid.value, editingSection.value.guid, payload)
      } else {
        payload.order_index = insertAtIndex.value ?? allSections.value.length
        await createPageLayoutSection(layoutGuid.value, payload)
      }
      showConfigDialog.value = false
      await reloadLayout()
    } catch (error) {
      logger.error('Error saving section:', error)
    } finally {
      savingSection.value = false
    }
  }

  async function deleteSection(sectionGuid) {
    try {
      await deletePageLayoutSection(layoutGuid.value, sectionGuid)
      await reloadLayout()
    } catch (error) {
      logger.error('Error deleting section:', error)
    }
  }

  async function toggleSectionEnabled(section) {
    try {
      await updatePageLayoutSection(layoutGuid.value, section.guid, {
        is_enabled: !section.is_enabled,
      })
      await reloadLayout()
    } catch (error) {
      logger.error('Error toggling section:', error)
    }
  }

  async function createLayout(name, slug) {
    try {
      const layout = await createPageLayout({
        name,
        slug,
        is_active: true,
      })
      layoutGuid.value = layout.guid
      allSections.value = []
      editMode.value = true
      await loadReferenceData()
      return layout
    } catch (error) {
      logger.error('Error creating layout:', error)
      throw error
    }
  }

  const editor = {
    editMode,
    layoutExists,
    layoutGuid,
    allSections,
    genreOptions,
    listOptions,
    platformOptions,
    saving,
    showConfigDialog,
    editingSection,
    savingSection,
    init,
    toggleEditMode,
    reloadLayout,
    moveSection,
    openAddDialog,
    openEditDialog,
    saveSection,
    deleteSection,
    toggleSectionEnabled,
    createLayout,
  }

  return editor
}

export function provideLayoutEditor(editor) {
  provide(LAYOUT_EDITOR_KEY, editor)
  const activeEditor = inject(LAYOUT_TOOLBAR_KEY, null)
  if (!activeEditor) return
  onMounted(() => {
    activeEditor.value = editor
  })
  onBeforeUnmount(() => {
    if (activeEditor.value === editor) activeEditor.value = null
  })
}

export function useLayoutEditorInject() {
  return inject(LAYOUT_EDITOR_KEY, null)
}
