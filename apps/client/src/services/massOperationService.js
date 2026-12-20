import { adminResource } from 'src/services/adminResource'
import { api } from 'boot/axios'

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
