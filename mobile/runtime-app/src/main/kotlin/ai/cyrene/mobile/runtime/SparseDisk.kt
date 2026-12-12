package ai.cyrene.mobile.runtime

import java.io.File
import java.io.InputStream
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.DigestInputStream
import java.security.MessageDigest
import java.util.zip.GZIPInputStream

/** Preserve zero-filled disk regions as holes, including trailing free space. */
internal object SparseDisk {
    private const val BUFFER_BYTES = 256 * 1024
    private const val PROGRESS_STRIDE_BYTES = 4L * 1024 * 1024

    fun copyGzip(
        asset: InputStream,
        destination: File,
        compressedDigest: MessageDigest,
        unpackedDigest: MessageDigest,
        onProgress: (Long) -> Unit,
    ) {
        DigestInputStream(asset, compressedDigest).use { compressed ->
            GZIPInputStream(compressed, BUFFER_BYTES).use { unpacked ->
                copy(unpacked, destination, unpackedDigest, onProgress)
                // Hash any trailing asset bytes before closing gzip closes its source.
                val buffer = ByteArray(4096)
                while (compressed.read(buffer) >= 0) { /* drain */ }
            }
        }
    }

    fun copy(input: InputStream, destination: File, digest: MessageDigest? = null, onProgress: (Long) -> Unit = {}) {
        RandomAccessFile(destination, "rw").use { output ->
            output.setLength(0)
            val buffer = ByteArray(BUFFER_BYTES)
            val view = ByteBuffer.wrap(buffer).order(ByteOrder.nativeOrder())
            var position = 0L
            var writtenPosition = 0L
            var lastReported = 0L
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                if (count == 0) continue
                digest?.update(buffer, 0, count)
                if (!isAllZero(buffer, view, count)) {
                    if (writtenPosition != position) output.seek(position)
                    output.write(buffer, 0, count)
                    writtenPosition = position + count
                }
                position += count
                if (position - lastReported >= PROGRESS_STRIDE_BYTES) {
                    lastReported = position
                    onProgress(position)
                }
            }
            if (position > lastReported) onProgress(position)
            output.setLength(position)
            output.fd.sync()
        }
    }

    private fun isAllZero(buffer: ByteArray, view: ByteBuffer, count: Int): Boolean {
        val aligned = count and 7.inv()
        var index = 0
        while (index < aligned) {
            if (view.getLong(index) != 0L) return false
            index += 8
        }
        while (index < count) {
            if (buffer[index] != 0.toByte()) return false
            index++
        }
        return true
    }
}
