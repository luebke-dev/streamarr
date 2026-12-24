import { adminResource } from 'src/features/admin/common/adminResource'
import { api } from 'src/shared/api/client'

const BASE = '/api/mass-operations'

export const {
  list: listMassOperations,
  create: createMassOperation,
  update: updateMassOperation,
  remove: deleteMassOperation,
} = adminResource(BASE)

export async function dryRunMassOperation(guid) {
  const { data } = await api.post(`${BASE}/${guid}/dry-run`)
  return data
}

export async function runMassOperationNow(guid) {
  const { data } = await api.post(`${BASE}/${guid}/run`)
  return data
}
