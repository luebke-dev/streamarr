package media.streamarr.player

/** Per playback. The main thread selects the route, Media3 loader threads read it.
 * HLS can retain absolute segment URLs from any earlier playlist refresh. */
internal class StreamRoute(url: String) {
    private val initial = url.substringBefore("/api/stream/", "")
    private data class Routes(val bases: Set<String>, val active: String)
    @Volatile private var routes = Routes(setOf(initial), initial)

    fun select(source: String, target: String) {
        if (source != initial || !source.startsWith("https://") || !target.startsWith("https://")) return
        routes = Routes(routes.bases + target, target)
    }

    fun resolve(url: String): String {
        val snapshot = routes
        val base = url.substringBefore("/api/stream/", "")
        if (base.isEmpty() || base == snapshot.active || base !in snapshot.bases) return url
        return snapshot.active + url.substring(base.length)
    }
}
