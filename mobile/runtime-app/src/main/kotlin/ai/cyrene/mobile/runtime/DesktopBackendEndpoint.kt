package ai.cyrene.mobile.runtime

import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.security.SecureRandom
import java.util.Base64

/** Credentials are returned only through the signature-protected Binder API. */
class DesktopBackendEndpoint(savedToken: String? = null) {
    val port: Int = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { it.localPort }
    val token: String = savedToken ?: ByteArray(32).also { SecureRandom().nextBytes(it) }
        .let { Base64.getUrlEncoder().withoutPadding().encodeToString(it) }
    val url: String get() = "http://127.0.0.1:$port"

    fun healthy(timeoutMs: Int = 5000): Boolean = runCatching {
        require(timeoutMs > 0)
        val deadline = System.nanoTime() + timeoutMs.toLong() * 1_000_000
        fun remaining(): Int {
            val nanos = deadline - System.nanoTime()
            if (nanos <= 0) throw SocketTimeoutException("Health check deadline expired")
            return ((nanos + 999_999) / 1_000_000).coerceAtMost(Int.MAX_VALUE.toLong()).toInt()
        }
        Socket().use { socket ->
            socket.connect(InetSocketAddress("127.0.0.1", port), remaining())
            socket.getOutputStream().write(
                ("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:$port\r\n" +
                    "X-Cyrene-Token: $token\r\nConnection: close\r\n\r\n").toByteArray(Charsets.US_ASCII)
            )
            val buffer = ByteArray(128)
            var length = 0
            val input = socket.getInputStream()
            loop@ while (length < buffer.size) {
                socket.soTimeout = remaining()
                val read = input.read(buffer, length, buffer.size - length)
                if (read < 0) break
                for (index in length until length + read) {
                    if (buffer[index] == 10.toByte()) {
                        length = index
                        break@loop
                    }
                }
                length += read
            }
            String(buffer, 0, length, Charsets.US_ASCII).startsWith("HTTP/1.1 200 ")
        }
    }.getOrDefault(false)
}
