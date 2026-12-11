package ai.cyrene.mobile.desktop

import java.io.InputStream
import java.io.OutputStream
import java.net.URI

/** Exact-build static resources only. HTML, API, ranges and unknown builds use the backend. */
internal class WorkbenchAssets(private val open: (String) -> InputStream) {
    internal data class LocalAsset(val mime: String, val stream: InputStream)

    private val version = runCatching {
        open("workbench/version.txt").bufferedReader().use { it.readText().trim() }
    }.getOrNull()

    // Becomes true only after a request on this session proves the guest's HTML
    // matches our exact APK build revision (e.g., fonts.css?v=<version>).
    @Volatile
    private var exactBuildMatched = false

    fun openAsset(method: String, rawTarget: String, hasRange: Boolean = false): LocalAsset? = runCatching {
        if (version.isNullOrBlank() || method != "GET" || hasRange) return null
        val uri = URI(rawTarget)
        openAssetFromParts(uri.rawPath ?: return null, uri.rawQuery)
    }.getOrNull()

    fun openAssetFromParts(rawPath: String, rawQuery: String?): LocalAsset? = runCatching {
        if (version.isNullOrBlank() || !rawPath.startsWith("/static/app/")) return null
        val path = rawPath.removePrefix("/static/app/")
        if (!SAFE_PATH.matches(path) || path.split('/').any { it == ".." || it == "." }) return null
        val versionMatches = rawQuery == "v=$version"
        if (versionMatches) exactBuildMatched = true
        val isContentHashedChunk = path.startsWith("compiled/chunks/") && rawQuery.isNullOrEmpty()
        val isPinnedVendor = exactBuildMatched && rawQuery.isNullOrEmpty() && isPinnedVendorAsset(path)
        if (!versionMatches && !isContentHashedChunk && !isPinnedVendor) return null
        val mime = mimeType(path) ?: return null
        LocalAsset(mime, open("workbench/app/$path"))
    }.getOrNull()

    fun response(request: ProxyRequest, keepAlive: Boolean = false): ByteArray? = runCatching {
        val asset = matchRequest(request) ?: return null
        val body = asset.stream.use { it.readBytes() }
        headerBytes(asset.mime, body.size, keepAlive) + body
    }.getOrNull()

    fun writeResponse(request: ProxyRequest, output: OutputStream, keepAlive: Boolean = false): Boolean {
        val asset = matchRequest(request) ?: return false
        val body = runCatching { asset.stream.use { it.readBytes() } }.getOrNull() ?: return false
        output.write(headerBytes(asset.mime, body.size, keepAlive))
        output.write(body)
        output.flush()
        return true
    }

    private fun matchRequest(request: ProxyRequest): LocalAsset? {
        if (!request.line.startsWith("GET ") ||
            request.values("content-length").isNotEmpty() ||
            request.values("transfer-encoding").isNotEmpty()
        ) return null
        val firstSpace = request.line.indexOf(' ')
        val secondSpace = if (firstSpace >= 0) request.line.indexOf(' ', firstSpace + 1) else -1
        if (secondSpace <= firstSpace + 1) return null
        val target = request.line.substring(firstSpace + 1, secondSpace)
        return openAsset("GET", target, request.values("range").isNotEmpty())
    }

    private fun headerBytes(mime: String, length: Int, keepAlive: Boolean): ByteArray {
        val connection = if (keepAlive) "keep-alive" else "close"
        return ("HTTP/1.1 200 OK\r\nContent-Type: $mime\r\nContent-Length: $length\r\n" +
            "Cache-Control: $IMMUTABLE_CACHE_CONTROL\r\nConnection: $connection\r\n\r\n")
            .toByteArray(Charsets.ISO_8859_1)
    }

    companion object {
        internal const val IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
        private val SAFE_PATH = Regex("[A-Za-z0-9_./-]+")
        private val PINNED_VENDOR_FILES = setOf(
            "marked.min.js",
            "katex/katex.min.js",
            "katex/katex.min.css",
            "react.production.min.js",
            "react-dom.production.min.js",
            "purify.min.js",
            "highlight.min.js",
            "highlight.min.css",
            "echarts.min.js",
            "leaflet.js",
            "leaflet.css",
            "logo-mark.png",
            "logo-mark-dark.png",
            "compiled/pdf.js",
            "compiled/elk-worker.min.js",
        )

        private fun isPinnedVendorAsset(path: String): Boolean =
            path in PINNED_VENDOR_FILES ||
                (path.startsWith("katex/fonts/") && (path.endsWith(".woff2") || path.endsWith(".woff") || path.endsWith(".ttf"))) ||
                (path.startsWith("pdfjs/") && (path.endsWith(".js") || path.endsWith(".mjs") || path.endsWith(".css")))

        private fun mimeType(path: String): String? = when (path.substringAfterLast('.')) {
            "js", "mjs" -> "application/javascript"
            "css" -> "text/css"
            "woff2" -> "font/woff2"
            "woff" -> "font/woff"
            "ttf" -> "font/ttf"
            "svg" -> "image/svg+xml"
            "png" -> "image/png"
            else -> null
        }
    }
}
