export default {
  // Membership page
  membership: {
    title: 'Mitgliedschaft',
    subtitle: 'Verwalten Sie Ihr Abonnement und Ihre Rechnungsinformationen',
    currentPlan: 'Aktueller Plan',
    planDetails: 'Plan-Details',
    month: 'Monat',
    features: 'Funktionen',
    nextBilling: 'Nächste Abrechnung',
    expiringWarning: 'Ihr Abonnement läuft bald ab',
    billingCycle: 'Abrechnungszyklus',
    monthly: 'Monatlich',
    yearly: 'Jährlich',
    availablePlans: 'Verfügbare Pläne',
    upgradeSubtitle: 'Wählen Sie den Plan, der am besten zu Ihnen passt',
    mostPopular: 'Am beliebtesten',
    upgrade: 'Upgraden',
    downgrade: 'Downgraden',
    subscribe: 'Abonnieren',
    noActivePlan: 'Sie haben derzeit kein aktives Abonnement. Wählen Sie unten einen Plan.',
    noPaymentMethod: 'Keine Zahlungsmethode hinterlegt',
    screens: 'Bildschirme',
    downloads: 'Downloads',

    // Feature bullets (built from Group permissions)
    featureLibraries: '{count} Bibliothek(en) verfügbar',
    featureScreens: '{count} gleichzeitige(r) Stream(s)',
    featureVideoQuality: 'Videoqualität bis {quality}',
    featureAudio_lossy: 'Audio in komprimierter Qualität',
    featureAudio_lossless: 'Verlustfreies Audio',
    featureDownloads: 'Offline-Downloads',

    // Plan management
    changePlan: 'Plan ändern',
    upgradePlan: 'Plan upgraden',
    downgradePlan: 'Plan downgraden',
    cancelSubscription: 'Abonnement kündigen',
    renewSubscription: 'Abonnement erneuern',
    renewNow: 'Jetzt erneuern',

    // Payment methods
    paymentMethod: 'Zahlungsmethode',
    paymentMethods: 'Zahlungsmethoden',
    currentPaymentMethod: 'Aktuelle Zahlungsmethode',
    addPaymentMethod: 'Zahlungsmethode hinzufügen',
    updatePaymentMethod: 'Zahlungsmethode aktualisieren',
    updatePayment: 'Zahlung aktualisieren',
    deletePaymentMethod: 'Zahlungsmethode löschen',
    setAsDefault: 'Als Standard festlegen',
    defaultPaymentMethod: 'Standard-Zahlungsmethode',
    paymentDisabled: 'Zahlungen sind auf diesem Server nicht konfiguriert.',

    // Card details
    cardNumber: 'Kartennummer',
    expiryDate: 'Ablaufdatum',
    expiry: 'Ablaufdatum',
    expires: 'Läuft ab',
    cvv: 'CVV',
    cardholderName: 'Name des Karteninhabers',

    // Billing history
    billingHistory: 'Rechnungshistorie',
    downloadInvoice: 'Rechnung herunterladen',
    viewInvoice: 'Rechnung anzeigen',
    noBillingHistory: 'Noch keine Rechnungen vorhanden',

    // Plan change dialog
    selectNewPlan: 'Neuen Plan auswählen',
    confirmPlanChange: 'Plan-Änderung bestätigen',
    changePlanConfirmation: 'Sie sind dabei, Ihren Plan auf {planName} zu ändern',
    newPlan: 'Neuer Plan',
    changeEffective: 'Änderungen werden sofort wirksam',
    confirmChange: 'Änderung bestätigen',
    planChangeEffective: 'Die Plan-Änderung wird am {date} wirksam',
    proratedAmount: 'Anteiliger Betrag: {amount}',

    // Buttons
    save: 'Speichern',
    cancel: 'Abbrechen',
    confirm: 'Bestätigen',
    close: 'Schließen',
    keepSubscription: 'Abonnement behalten',
    confirmCancel: 'Kündigung bestätigen',

    // Cancel subscription
    cancelConfirmation: 'Sind Sie sicher, dass Sie Ihr Abonnement kündigen möchten?',
    cancelWarning:
      'Ihr Zugang bleibt bis zum {date} aktiv. Danach verlieren Sie den Zugriff auf alle Inhalte.',
    cancellingSubscription: 'Abonnement wird gekündigt...',

    // Status indicators
    status: {
      active: 'Aktiv',
      expiring: 'Läuft ab',
      cancelled: 'Gekündigt',
    },

    // Billing table headers
    billing: {
      date: 'Datum',
      plan: 'Plan',
      amount: 'Betrag',
      status: 'Status',
      actions: 'Aktionen',
      paid: 'Bezahlt',
      failed: 'Fehlgeschlagen',
    },

    // Success messages
    planUpgraded: 'Plan erfolgreich aktualisiert',
    planDowngraded: 'Plan erfolgreich herabgestuft',
    subscriptionCancelled: 'Abonnement erfolgreich gekündigt',
    subscriptionRenewed: 'Abonnement erfolgreich erneuert',
    renewalSuccess: 'Abonnement erfolgreich erneuert',
    planChangeSuccess: 'Plan erfolgreich geändert',
    paymentMethodAdded: 'Zahlungsmethode erfolgreich hinzugefügt',
    paymentMethodUpdated: 'Zahlungsmethode erfolgreich aktualisiert',
    paymentUpdateSuccess: 'Zahlungsmethode erfolgreich aktualisiert',
    paymentMethodDeleted: 'Zahlungsmethode erfolgreich gelöscht',
    invoiceDownloaded: 'Rechnung erfolgreich heruntergeladen',

    // Error messages
    planUpgradeError: 'Fehler beim Aktualisieren des Plans',
    planDowngradeError: 'Fehler beim Herabstufen des Plans',
    cancellationError: 'Fehler beim Kündigen des Abonnements',
    renewalError: 'Fehler beim Erneuern des Abonnements',
    planChangeError: 'Fehler beim Ändern des Plans',
    paymentMethodError: 'Fehler bei der Zahlungsmethode',
    paymentUpdateError: 'Fehler beim Aktualisieren der Zahlungsmethode',
    downloadError: 'Fehler beim Herunterladen der Rechnung',
    billingLoadError: 'Fehler beim Laden der Rechnungsübersicht',
    invoiceUnavailable: 'Rechnung steht nicht zum Download bereit',
    loadingError: 'Fehler beim Laden der Mitgliedschaftsdaten',

    // Loading messages
    processing: 'Wird verarbeitet...',
    loadingMembership: 'Mitgliedschaftsdaten werden geladen...',
    processingPayment: 'Zahlung wird verarbeitet...',
    updatingPlan: 'Plan wird aktualisiert...',
    changingPlan: 'Plan wird geändert...',
    updatingPayment: 'Zahlungsmethode wird aktualisiert...',
    downloadingInvoice: 'Rechnung wird heruntergeladen...',
    savingPaymentMethod: 'Zahlungsmethode wird gespeichert...',

    // Subscription plans
    plans: {
      basic: {
        name: 'Basic',
        price: '10',
        currency: '€',
        description: 'Perfekt für Einsteiger',
        features: [
          'Unbegrenzt Filme streamen',
          'Unbegrenzt Serien streamen',
          'Unbegrenzt Bücher lesen',
          '4K Ultra HD-Qualität',
          '1 gleichzeitiger Stream',
        ],
      },
      standard: {
        name: 'Standard',
        price: '17,50',
        currency: '€',
        description: 'Für Musik- und Filmliebhaber',
        features: [
          'Unbegrenzt Filme streamen',
          'Unbegrenzt Serien streamen',
          'Unbegrenzt Bücher lesen',
          'Unbegrenzt Musik streamen',
          '4K Ultra HD-Qualität',
          '2 gleichzeitige Streams',
        ],
      },
      premium: {
        name: 'Premium',
        price: '30',
        currency: '€',
        description: 'Alles inklusive Spiele',
        features: [
          'Unbegrenzt Filme streamen',
          'Unbegrenzt Serien streamen',
          'Unbegrenzt Bücher lesen',
          'Unbegrenzt Musik streamen',
          'Unbegrenzt Spiele herunterladen',
          '4K Ultra HD-Qualität',
          '4 gleichzeitige Streams',
        ],
      },
      ultra: {
        name: 'Ultra',
        price: '80',
        currency: '€',
        description: 'Das ultimative Entertainment-Erlebnis',
        features: [
          'Unbegrenzt Filme streamen',
          'Unbegrenzt Serien streamen',
          'Unbegrenzt Bücher lesen',
          'Unbegrenzt Musik streamen',
          'Unbegrenzt Spiele herunterladen',
          'Spiele-Streaming (Cloud Gaming)',
          '4K Ultra HD-Qualität',
          '4 gleichzeitige Streams',
          'Dolby Atmos Audio',
          'Prioritäts-Support',
        ],
      },
    },
  },

  // Episode Play Page,
  voucher: {
    sectionTitle: 'Gutschein einlösen',
    sectionSubtitle: 'Du hast einen Code? Hier kannst du ihn einlösen.',
    codeLabel: 'Gutschein-Code',
    codePlaceholder: 'z.B. ABCD-1234-EFGH',
    redeem: 'Einlösen',
    redeemSuccessNew: 'Mitgliedschaft aktiviert',
    redeemSuccessExtend: 'Mitgliedschaft verlängert',
    errorNotFound: 'Gutschein-Code nicht gefunden',
    errorInactive: 'Dieser Gutschein ist nicht aktiv',
    errorExhausted: 'Dieser Gutschein wurde bereits aufgebraucht',
    errorExpired: 'Dieser Gutschein ist abgelaufen',
    errorConflict: 'Du hast bereits ein anderes aktives Abonnement. Bitte kündige es zuerst.',
    errorGeneric: 'Fehler beim Einlösen des Gutscheins',
  },
}
