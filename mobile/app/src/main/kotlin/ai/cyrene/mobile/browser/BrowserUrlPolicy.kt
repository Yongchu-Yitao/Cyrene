package ai.cyrene.mobile.browser

import java.net.URI

/** Keep the privileged Workbench and local Android services out of page WebViews. */
internal object BrowserUrlPolicy {
    private val ALLOWED_SCHEMES = setOf("https", "http")
    private val IPV4_PATTERN = Regex("[0-9.]+")

    fun allows(raw: String): Boolean = runCatching {
        if (raw.length > 8192) return false
        if (raw == "about:blank") return true
        val uri = URI(raw)
        val host = (uri.host ?: return false).lowercase().removeSuffix(".")
        uri.scheme in ALLOWED_SCHEMES && uri.rawUserInfo == null &&
            host != "localhost" && !host.endsWith(".localhost") &&
            !host.contains(':') && !host.startsWith('[') &&
            !IPV4_PATTERN.matches(host) && !host.startsWith("0x")
    }.getOrDefault(false)
}
