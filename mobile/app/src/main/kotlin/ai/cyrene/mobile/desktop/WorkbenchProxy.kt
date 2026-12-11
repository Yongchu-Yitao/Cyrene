package ai.cyrene.mobile.desktop

import java.io.BufferedInputStream
import java.io.InputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URI
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.Semaphore

/** Per-WebView loopback gateway. The backend bearer never enters HTML or URLs. */
class WorkbenchProxy(backendUrl: String, private val backendToken: String,
                     assetOpen: ((String) -> InputStream)? = null,
                     preferredPort: Int = 0) : AutoCloseable {
    private val assets = assetOpen?.let { WorkbenchAssets(it) }
    private val backend = URI(backendUrl).also {
        require(it.scheme == "http" && it.host == "127.0.0.1" && it.port in 1..65535)
        require(TOKEN_PATTERN.matches(backendToken))
    }
    // Prefer a stable loopback port when requested so Chromium preserves its HTTP
    // disk cache, V8 compiled JS bytecode cache, and localStorage across launches.
    // Auth relies on the per-session 256-bit HttpOnly cookie, not port secrecy.
    private val server = openLoopbackServer(preferredPort)
    private val executor = Executors.newCachedThreadPool { task ->
        Thread(task, "WorkbenchProxy").apply { isDaemon = true }
    }
    private val sockets = ConcurrentHashMap.newKeySet<Socket>()
    private val slots = Semaphore(32)
    private val secret = ByteArray(32).also { SecureRandom().nextBytes(it) }
        .let { Base64.getUrlEncoder().withoutPadding().encodeToString(it) }
    val cookieName = "cyrene_webview_" + secret.take(12)
    val cookie: String = "$cookieName=$secret"
    private val cookieBytes = cookie.toByteArray()
    private val expectedHost = "127.0.0.1:${server.localPort}"
    private val upstreamHostHeader = "Host: 127.0.0.1:${backend.port}\r\nX-Cyrene-Token: $backendToken\r\n"
    val origin: String = "http://127.0.0.1:${server.localPort}"
    val sessionCookie: String = "$cookie; Path=/; HttpOnly; SameSite=Strict"

    fun owns(url: String): Boolean = runCatching {
        val uri = URI(url)
        uri.scheme == "http" && uri.host == "127.0.0.1" && uri.port == server.localPort && uri.userInfo == null
    }.getOrDefault(false)

    internal fun interceptAsset(method: String, url: String, hasRange: Boolean = false): WorkbenchAssets.LocalAsset? {
        if (method != "GET" || hasRange || assets == null) return null
        val uri = runCatching { URI(url) }.getOrNull() ?: return null
        if (uri.scheme != "http" || uri.host != "127.0.0.1" || uri.port != server.localPort || uri.userInfo != null) return null
        val rawPath = uri.rawPath ?: return null
        return assets.openAssetFromParts(rawPath, uri.rawQuery)
    }

    init {
        executor.execute {
            while (!server.isClosed) {
                val socket = runCatching { server.accept() }.getOrNull() ?: break
                if (!slots.tryAcquire()) { socket.close(); continue }
                sockets.add(socket)
                runCatching { executor.execute { try { relay(socket) } finally {
                    sockets.remove(socket); socket.close(); slots.release()
                } } }.onFailure { sockets.remove(socket); socket.close(); slots.release() }
            }
        }
    }

    private fun wantsClose(request: ProxyRequest): Boolean =
        request.line.endsWith("HTTP/1.0") || request.values("connection").any {
            it.split(',').any { word -> word.trim().equals("close", true) }
        }

    private fun relay(client: Socket) {
        runCatching {
            client.soTimeout = 15_000
            client.tcpNoDelay = true
            val input = BufferedInputStream(client.getInputStream(), 16 * 1024)
            val clientOut = client.getOutputStream()
            // Retain buffered body/upgrade bytes, validate EVERY request on the
            // persistent connection, and serve consecutive local assets without
            // opening an upstream backend socket until an API/HTML request arrives.
            var first: ProxyRequest? = null
            while (true) {
                val request = readRequest(input) ?: return
                if (!authorize(request, client)) return
                val close = wantsClose(request)
                if (assets?.writeResponse(request, clientOut, keepAlive = !close) == true) {
                    if (close) return
                    continue
                }
                first = request
                break
            }
            val initial = first ?: return
            val upstream = Socket()
            sockets.add(upstream)
            try {
                upstream.connect(InetSocketAddress(backend.host, backend.port), 15_000)
                upstream.tcpNoDelay = true
                client.soTimeout = 0
                val output = upstream.getOutputStream()
                executor.execute {
                    try {
                        var request = initial
                        while (true) {
                            val upgrade = request.values("upgrade").singleOrNull()?.equals("websocket", true) == true
                            val rewritten = buildString(256) {
                                append(request.line).append("\r\n")
                                for ((key, value) in request.headers) {
                                    if (key !in STRIPPED_HEADERS) append(key).append(": ").append(value).append("\r\n")
                                }
                                append(upstreamHostHeader)
                                val close = wantsClose(request)
                                append("Connection: ").append(if (upgrade) "Upgrade" else if (close) "close" else "keep-alive").append("\r\n\r\n")
                            }
                            output.write(rewritten.toByteArray(Charsets.ISO_8859_1))
                            if (upgrade) { input.copyTo(output, RELAY_BUFFER_BYTES); break }
                            request.copyBody(input, output)
                            request = readRequest(input) ?: break
                            if (!authorize(request, client)) break
                        }
                        runCatching { upstream.shutdownOutput() }
                    } catch (_: Exception) {
                        // Invalid/truncated framing must not reach another request.
                        runCatching { upstream.close() }
                    }
                }
                // Streaming responses (including SSE) are relayed immediately;
                // never buffer a whole response or infer its message boundaries.
                upstream.getInputStream().copyTo(clientOut, RELAY_BUFFER_BYTES)
            } finally { sockets.remove(upstream); upstream.close() }
        }
    }

    private fun authorize(request: ProxyRequest, client: Socket): Boolean {
        val cookies = request.values("cookie").flatMap { it.split(';') }.map(String::trim)
        val authenticated = cookies.any { MessageDigest.isEqual(it.toByteArray(), cookieBytes) }
        val allowed = authenticated && request.values("origin").all { it == origin } &&
            request.values("sec-fetch-site").all { it == "same-origin" || it == "none" } &&
            request.values("host") == listOf(expectedHost)
        if (!allowed) client.getOutputStream().write(FORBIDDEN_RESPONSE)
        return allowed
    }

    override fun close() {
        server.close()
        sockets.forEach { runCatching { it.close() } }
        executor.shutdownNow()
    }

    companion object {
        internal const val DEFAULT_PREFERRED_PORT = 42430
        private const val RELAY_BUFFER_BYTES = 32 * 1024
        private val TOKEN_PATTERN = Regex("[A-Za-z0-9_-]{40,}")
        private val STRIPPED_HEADERS = setOf("host", "cookie", "x-cyrene-token", "connection", "proxy-authorization", "proxy-connection")
        private val FORBIDDEN_RESPONSE = "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray(Charsets.ISO_8859_1)

        private fun openLoopbackServer(preferredPort: Int): ServerSocket {
            val loopback = InetAddress.getByName("127.0.0.1")
            if (preferredPort in 1..65535) {
                runCatching {
                    return ServerSocket().apply {
                        reuseAddress = true
                        bind(InetSocketAddress(loopback, preferredPort), 32)
                    }
                }
            }
            return ServerSocket(0, 32, loopback)
        }
    }
}
