package ai.cyrene.mobile.desktop

import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.InputStream
import java.io.OutputStream

private val VALID_HTTP_VERSIONS = setOf("HTTP/1.0", "HTTP/1.1")
private val HEADER_NAME_PATTERN = Regex("[!#$%&'*+.^_`|~0-9A-Za-z-]+")
private val DIGITS_PATTERN = Regex("[0-9]+")
private val CRLF = byteArrayOf(13, 10)

/** HTTP/1 request framing; response bytes remain a transparent streaming tunnel. */
internal data class ProxyRequest(val line: String, val headers: List<Pair<String, String>>) {
    fun values(name: String) = headers.filter { it.first == name }.map { it.second }

    fun copyBody(input: InputStream, output: OutputStream) {
        if (values("transfer-encoding").isNotEmpty()) {
            val lineBuf = ByteArrayOutputStream(64)
            while (true) {
                val line = readProxyLine(input, lineBuf) ?: throw EOFException()
                val size = line.substringBefore(';').trim().toLong(16)
                require(size >= 0)
                output.write((line + "\r\n").toByteArray(Charsets.ISO_8859_1))
                if (size == 0L) {
                    var trailerBytes = 0
                    while (true) {
                        val trailer = readProxyLine(input, lineBuf) ?: throw EOFException()
                        trailerBytes += trailer.length + 2
                        require(trailerBytes <= 65536)
                        output.write((trailer + "\r\n").toByteArray(Charsets.ISO_8859_1))
                        if (trailer.isEmpty()) return
                    }
                }
                copyExactly(input, output, size)
                require(input.read() == 13 && input.read() == 10)
                output.write(CRLF)
            }
        }
        val contentLength = values("content-length").singleOrNull()?.toLong() ?: 0L
        if (contentLength > 0L) copyExactly(input, output, contentLength)
    }
}

internal fun readProxyLine(input: InputStream, bytes: ByteArrayOutputStream = ByteArrayOutputStream(128)): String? {
    bytes.reset()
    while (bytes.size() < 65536) {
        val value = input.read()
        if (value == -1) { if (bytes.size() == 0) return null; throw EOFException() }
        if (value == 13) {
            require(input.read() == 10)
            return bytes.toString("ISO-8859-1")
        }
        require(value != 10)
        bytes.write(value)
    }
    error("HTTP line too long")
}

internal fun readRequest(input: InputStream): ProxyRequest? {
    val lineBuf = ByteArrayOutputStream(256)
    val line = readProxyLine(input, lineBuf) ?: return null
    val parts = line.split(' ')
    require(parts.size == 3 && parts[1].startsWith('/') && !parts[1].startsWith("//"))
    require(parts[2] in VALID_HTTP_VERSIONS)
    val headers = mutableListOf<Pair<String, String>>()
    var size = line.length + 2
    while (true) {
        val header = readProxyLine(input, lineBuf) ?: throw EOFException()
        size += header.length + 2
        require(size <= 65536)
        if (header.isEmpty()) break
        val colon = header.indexOf(':')
        require(colon > 0)
        val name = header.substring(0, colon)
        require(HEADER_NAME_PATTERN.matches(name))
        val value = header.substring(colon + 1).trim()
        require(value.none { it.code < 32 && it != '\t' || it.code == 127 })
        headers.add(name.lowercase() to value)
    }
    return ProxyRequest(line, headers).also {
        val lengths = it.values("content-length")
        val encodings = it.values("transfer-encoding")
        require(lengths.size <= 1 && encodings.size <= 1)
        require(lengths.isEmpty() || encodings.isEmpty())
        require(lengths.all { value -> DIGITS_PATTERN.matches(value) && value.toLong() >= 0 })
        require(encodings.all { value -> value.equals("chunked", true) })
    }
}

private fun copyExactly(input: InputStream, output: OutputStream, size: Long) {
    if (size <= 0L) return
    var remaining = size
    val buffer = ByteArray(minOf(size, 32L * 1024).toInt())
    while (remaining > 0) {
        val count = input.read(buffer, 0, minOf(buffer.size.toLong(), remaining).toInt())
        if (count < 0) throw EOFException()
        output.write(buffer, 0, count)
        remaining -= count
    }
}
