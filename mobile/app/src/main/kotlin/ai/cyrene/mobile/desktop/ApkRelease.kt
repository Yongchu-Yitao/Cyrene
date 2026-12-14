package ai.cyrene.mobile.desktop

import java.io.EOFException
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

internal data class ApkRelease(val version: String, val size: Long, val sha256: String) {
    init {
        require(Regex("""\d+(?:\.\d+){2,3}(?:-(?:dev|alpha|beta|rc)\d+)?""").matches(version))
        require(size > 0 && Regex("[a-f0-9]{64}").matches(sha256))
    }

    // The host never follows a caller-supplied URL or accepts a caller-supplied file path.
    val url get() = "https://github.com/Yongchu-Yitao/Cyrene/releases/download/v$version/Cyrene-$version-android-arm64.apk"

    // The digest in the filename binds partial bytes to one exact release, even after process death.
    fun fetch(
        target: File,
        open: (URL) -> HttpURLConnection = { it.openConnection() as HttpURLConnection },
        progress: (Long) -> Unit,
    ) {
        val directory = checkNotNull(target.parentFile)
        val partial = File(directory, "${target.name}.part")
        directory.mkdirs()
        directory.listFiles()?.filter { it != target && it != partial }?.forEach { it.delete() }
        if (target.isFile) {
            if (matches(target)) return
            check(target.delete())
        }
        if (partial.length() >= size) {
            if (matches(partial)) {
                check(partial.renameTo(target))
                return
            }
            check(partial.delete())
        }
        val offset = partial.length()
        progress(offset)
        if (!receive(partial, offset, open, progress)) {
            // A rejected/invalid range must never be appended. Retry once without Range.
            check(receive(partial, 0, open, progress))
        }
        check(partial.renameTo(target))
    }

    private fun receive(
        partial: File,
        offset: Long,
        open: (URL) -> HttpURLConnection,
        progress: (Long) -> Unit,
    ): Boolean {
        val connection = open(URL(url))
        connection.connectTimeout = 15_000
        connection.readTimeout = 60_000
        connection.setRequestProperty("Accept-Encoding", "identity")
        if (offset > 0) connection.setRequestProperty("Range", "bytes=$offset-")
        try {
            val status = connection.responseCode
            check(connection.url.protocol == "https")
            val append = when {
                status == 200 -> false
                offset > 0 && status == 416 -> return false
                offset > 0 && status == 206 -> {
                    val range = connection.getHeaderField("Content-Range")
                    if (range != "bytes $offset-${size - 1}/$size") return false
                    true
                }
                else -> error("Unexpected APK response: $status")
            }
            val hash = MessageDigest.getInstance("SHA-256")
            if (append) hashFile(partial, hash)
            var count = if (append) offset else 0L
            if (!append && partial.length() > 0) progress(0)
            connection.inputStream.use { input ->
                FileOutputStream(partial, append).use { output ->
                    val buffer = ByteArray(128 * 1024)
                    while (true) {
                        val read = input.read(buffer)
                        if (read < 0) break
                        if (read > size - count) {
                            partial.delete()
                            error("Oversized APK")
                        }
                        output.write(buffer, 0, read)
                        hash.update(buffer, 0, read)
                        count += read
                        progress(count)
                    }
                    // Preserve the prefix on transport failure or a premature EOF.
                    if (count != size) throw EOFException("Incomplete APK")
                    output.fd.sync()
                }
            }
            if (!verified(hash)) {
                check(partial.delete())
                error("APK digest mismatch")
            }
            return true
        } finally {
            connection.disconnect()
        }
    }

    fun matches(file: File): Boolean {
        if (file.length() != size) return false
        val hash = MessageDigest.getInstance("SHA-256")
        hashFile(file, hash)
        return verified(hash)
    }

    private fun hashFile(file: File, hash: MessageDigest) {
        file.inputStream().use { input ->
            val buffer = ByteArray(128 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                hash.update(buffer, 0, count)
            }
        }
    }

    private fun verified(hash: MessageDigest) =
        hash.digest().joinToString("") { "%02x".format(it) } == sha256
}
