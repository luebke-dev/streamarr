export default {
  stores: {
    title: 'Meine Store-Bibliotheken',
    shared: 'Freigegebene Store-Bibliotheken',
    empty: 'Keine Bibliotheken freigegeben.',
    changed:
      'Die Store-Bibliothek hat sich geändert. Prüfe die aktualisierte Liste, bevor du sie freigibst.',
    failure: 'Bibliothek konnte nicht aktualisiert werden.',
    count: '{count} Titel',
    last: 'Letzter Abgleich am {when}',
    host: 'Profilhost · {host}',
    share: 'Titel, Host und Installationsstatus mit den Serveradmins teilen',
    steam:
      'Nutze deine Steam-ID und deinen Web-API-Schlüssel für diesen Abgleich. Streamarr hält die Liste privat und verwirft den Schlüssel. Zugriffe über Steam Families können unbekannt bleiben.',
    direct:
      'Öffne den Store und melde dich an, um Titel und Store-IDs abzugleichen. Danach findest du die Liste hier. Installierte Spiele starten in deinem privaten Launcher.',
    steamId: 'Steam-ID (17 Stellen)',
    key: 'Steam-Web-API-Schlüssel',
    connect: 'Verbinden',
    refresh: 'Jetzt abgleichen',
    refreshOpen: 'Im Launcher aktualisieren',
    connectOpen: 'Im Launcher verbinden',
    open: 'Launcher öffnen',
    disconnect: 'Verbindung trennen',
    confirm:
      'Abgeglichene {store}-Liste entfernen und Freigabe beenden? Dein privater Launcher und deine Installationen bleiben erhalten.',
    server:
      'Serverversion auf {host} · {edition} · {release} · Kompatibilität und Lizenz erforderlich',
    separate: 'Diese Ausgabe erfordert eine eigene Installation.',
    detail: 'Freigegebenes Spiel öffnen',
    installed: 'Im Profil installiert',
    absent: 'Im Profil nicht installiert',
    unsure: 'Installation unbekannt',
    status: {
      disconnected: 'Nicht verbunden',
      pending: 'Wartet auf den Launcher',
      login: 'Im Store anmelden',
      stale: 'Zugriff durch erneuten Abgleich prüfen',
      signed_out: 'Abgemeldet',
      ready: 'Abgeglichen',
      partial: 'Unvollständige Bibliothek',
      private: 'Profilsichtbarkeit und API-Zugriff prüfen',
      unavailable: 'Store nicht erreichbar',
      expired: 'Zeit für den Abgleich abgelaufen',
    },
    access: {
      owned: 'Im Besitz',
      shared: 'Geteilter Zugriff',
      unknown: 'Zugriff unbekannt',
    },
  },
}
