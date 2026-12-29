// A Play install can use an existing server entitlement. Omit checkout even
// when the connected server advertises paid subscriptions.
export const supportsBilling = process.env.STREAMARR_DISTRIBUTION !== 'play'
