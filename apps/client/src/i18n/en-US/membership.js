export default {
  // Membership page
  membership: {
    title: 'Membership',
    subtitle: 'Manage your subscription and billing information',
    currentPlan: 'Current Plan',
    planDetails: 'Plan Details',
    month: 'month',
    features: 'Features',
    nextBilling: 'Next billing',
    expiringWarning: 'Your subscription is expiring soon',
    billingCycle: 'Billing Cycle',
    monthly: 'Monthly',
    yearly: 'Yearly',
    availablePlans: 'Available Plans',
    upgradeSubtitle: 'Choose the plan that works best for you',
    mostPopular: 'Most Popular',
    upgrade: 'Upgrade',
    downgrade: 'Downgrade',
    subscribe: 'Subscribe',
    noActivePlan: 'You do not have an active subscription. Pick a plan below.',
    noPaymentMethod: 'No payment method on file',
    screens: 'screens',
    downloads: 'downloads',

    // Feature bullets (built from Group permissions)
    featureLibraries: '{count} library/-ies available',
    featureScreens: '{count} concurrent stream(s)',
    featureVideoQuality: 'Video up to {quality}',
    featureAudio_lossy: 'Compressed audio',
    featureAudio_lossless: 'Lossless audio',
    featureDownloads: 'Offline downloads',

    // Plan management
    changePlan: 'Change Plan',
    upgradePlan: 'Upgrade Plan',
    downgradePlan: 'Downgrade Plan',
    cancelSubscription: 'Cancel Subscription',
    renewSubscription: 'Renew Subscription',
    renewNow: 'Renew Now',

    // Payment methods
    paymentMethod: 'Payment Method',
    paymentMethods: 'Payment Methods',
    currentPaymentMethod: 'Current Payment Method',
    addPaymentMethod: 'Add Payment Method',
    updatePaymentMethod: 'Update Payment Method',
    updatePayment: 'Update Payment',
    deletePaymentMethod: 'Delete Payment Method',
    setAsDefault: 'Set as Default',
    defaultPaymentMethod: 'Default Payment Method',
    paymentDisabled: 'Payments are not configured on this server.',

    // Card details
    cardNumber: 'Card Number',
    expiryDate: 'Expiry Date',
    expiry: 'Expiry',
    expires: 'Expires',
    cvv: 'CVV',
    cardholderName: 'Cardholder Name',

    // Billing history
    billingHistory: 'Billing History',
    downloadInvoice: 'Download Invoice',
    viewInvoice: 'View Invoice',
    noBillingHistory: 'No invoices yet',

    // Plan change dialog
    selectNewPlan: 'Select New Plan',
    confirmPlanChange: 'Confirm Plan Change',
    changePlanConfirmation: 'You are about to change your plan to {planName}',
    newPlan: 'New Plan',
    changeEffective: 'Changes will take effect immediately',
    confirmChange: 'Confirm Change',
    planChangeEffective: 'The plan change will take effect on {date}',
    proratedAmount: 'Prorated amount: {amount}',

    // Buttons
    save: 'Save',
    cancel: 'Cancel',
    confirm: 'Confirm',
    close: 'Close',
    keepSubscription: 'Keep Subscription',
    confirmCancel: 'Confirm Cancellation',

    // Cancel subscription
    cancelConfirmation: 'Are you sure you want to cancel your subscription?',
    cancelWarning:
      'Your access will remain active until {date}. After that, you will lose access to all content.',
    cancellingSubscription: 'Cancelling subscription...',

    // Status indicators
    status: {
      active: 'Active',
      expiring: 'Expiring',
      cancelled: 'Cancelled',
    },

    // Billing table headers
    billing: {
      date: 'Date',
      plan: 'Plan',
      amount: 'Amount',
      status: 'Status',
      actions: 'Actions',
      paid: 'Paid',
      failed: 'Failed',
    },

    // Success messages
    planUpgraded: 'Plan upgraded successfully',
    planDowngraded: 'Plan downgraded successfully',
    subscriptionCancelled: 'Subscription cancelled successfully',
    subscriptionRenewed: 'Subscription renewed successfully',
    renewalSuccess: 'Subscription renewed successfully',
    planChangeSuccess: 'Plan changed successfully',
    paymentMethodAdded: 'Payment method added successfully',
    paymentMethodUpdated: 'Payment method updated successfully',
    paymentUpdateSuccess: 'Payment method updated successfully',
    paymentMethodDeleted: 'Payment method deleted successfully',
    invoiceDownloaded: 'Invoice downloaded successfully',

    // Error messages
    planUpgradeError: 'Failed to upgrade plan',
    planDowngradeError: 'Failed to downgrade plan',
    cancellationError: 'Failed to cancel subscription',
    renewalError: 'Failed to renew subscription',
    planChangeError: 'Failed to change plan',
    paymentMethodError: 'Payment method error',
    paymentUpdateError: 'Failed to update payment method',
    downloadError: 'Failed to download invoice',
    billingLoadError: 'Failed to load billing history',
    invoiceUnavailable: 'Invoice is not available for download',
    loadingError: 'Failed to load membership data',

    // Loading messages
    processing: 'Processing...',
    loadingMembership: 'Loading membership data...',
    processingPayment: 'Processing payment...',
    updatingPlan: 'Updating plan...',
    changingPlan: 'Changing plan...',
    updatingPayment: 'Updating payment method...',
    downloadingInvoice: 'Downloading invoice...',
    savingPaymentMethod: 'Saving payment method...',

    // Subscription plans
    plans: {
      basic: {
        name: 'Basic',
        price: '10',
        currency: '€',
        description: 'Perfect for beginners',
        features: [
          'Unlimited Movie Streaming',
          'Unlimited TV Show Streaming',
          'Unlimited Book Access',
          '4K Ultra HD Quality',
          '1 Concurrent Stream',
        ],
      },
      standard: {
        name: 'Standard',
        price: '17.50',
        currency: '€',
        description: 'For music and movie lovers',
        features: [
          'Unlimited Movie Streaming',
          'Unlimited TV Show Streaming',
          'Unlimited Book Access',
          'Unlimited Music Streaming',
          '4K Ultra HD Quality',
          '2 Concurrent Streams',
        ],
      },
      premium: {
        name: 'Premium',
        price: '30',
        currency: '€',
        description: 'Everything including games',
        features: [
          'Unlimited Movie Streaming',
          'Unlimited TV Show Streaming',
          'Unlimited Book Access',
          'Unlimited Music Streaming',
          'Unlimited Game Downloads',
          '4K Ultra HD Quality',
          '4 Concurrent Streams',
        ],
      },
      ultra: {
        name: 'Ultra',
        price: '80',
        currency: '€',
        description: 'The ultimate entertainment experience',
        features: [
          'Unlimited Movie Streaming',
          'Unlimited TV Show Streaming',
          'Unlimited Book Access',
          'Unlimited Music Streaming',
          'Unlimited Game Downloads',
          'Game Streaming (Cloud Gaming)',
          '4K Ultra HD Quality',
          '4 Concurrent Streams',
          'Dolby Atmos Audio',
          'Priority Support',
        ],
      },
    },
  },
  voucher: {
    sectionTitle: 'Redeem Voucher',
    sectionSubtitle: 'Got a code? Redeem it here.',
    codeLabel: 'Voucher code',
    codePlaceholder: 'e.g. ABCD-1234-EFGH',
    redeem: 'Redeem',
    redeemSuccessNew: 'Membership activated',
    redeemSuccessExtend: 'Membership extended',
    errorNotFound: 'Voucher code not found',
    errorInactive: 'This voucher is not active',
    errorExhausted: 'This voucher has already been used up',
    errorExpired: 'This voucher has expired',
    errorConflict: 'You already have a different active subscription. Please cancel it first.',
    errorGeneric: 'Failed to redeem voucher',
  },
}
