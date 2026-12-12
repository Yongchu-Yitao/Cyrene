package ai.cyrene.mobile.runtime

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.File
import java.security.MessageDigest
import java.util.zip.GZIPOutputStream

class SparseDiskTest {
    @Test fun hashesWholeGzipAssetBeforeClosingItsStream() {
        val asset = File.createTempFile("cyrene-asset-", ".gz")
        val disk = File.createTempFile("cyrene-sparse-", ".disk")
        try {
            val bytes = "Cyrene root disk".toByteArray()
            GZIPOutputStream(asset.outputStream()).use { it.write(bytes) }
            // Exceed gzip's read-ahead so part of the asset must be drained separately.
            asset.appendBytes(ByteArray(512 * 1024) { 1 })
            val compressed = MessageDigest.getInstance("SHA-256")
            val unpacked = MessageDigest.getInstance("SHA-256")
            SparseDisk.copyGzip(asset.inputStream(), disk, compressed, unpacked) {}
            assertArrayEquals(MessageDigest.getInstance("SHA-256").digest(asset.readBytes()), compressed.digest())
            assertArrayEquals(MessageDigest.getInstance("SHA-256").digest(bytes), unpacked.digest())
            assertArrayEquals(bytes, disk.readBytes())
        } finally {
            asset.delete()
            disk.delete()
        }
    }

    @Test fun preservesDataAndTrailingHolesAcrossShortReads() {
        val bytes = ByteArray(200_003)
        bytes[0] = 12
        bytes[65_537] = 42
        bytes[131_072] = -1
        val source = object : ByteArrayInputStream(bytes) {
            override fun read(b: ByteArray, off: Int, len: Int): Int =
                super.read(b, off, minOf(len, 701))
        }
        val output = File.createTempFile("cyrene-sparse-", ".disk")
        try {
            output.writeBytes(ByteArray(300_000) { 7 })
            val digest = MessageDigest.getInstance("SHA-256")
            val counts = mutableListOf<Long>()
            SparseDisk.copy(source, output, digest) { counts.add(it) }
            assertArrayEquals(MessageDigest.getInstance("SHA-256").digest(bytes), digest.digest())
            assertEquals(bytes.size.toLong(), counts.last())
            assertEquals(true, counts.zipWithNext().all { (a, b) -> b > a })
            assertEquals(bytes.size.toLong(), output.length())
            assertArrayEquals(bytes, output.readBytes())
        } finally { output.delete() }
    }

    @Test fun preservesAllZeroDiskAndTruncatesToEmpty() {
        val output = File.createTempFile("cyrene-sparse-", ".disk")
        try {
            val bytes = ByteArray(131_073)
            SparseDisk.copy(bytes.inputStream(), output)
            assertEquals(bytes.size.toLong(), output.length())
            assertArrayEquals(bytes, output.readBytes())
            SparseDisk.copy(byteArrayOf().inputStream(), output)
            assertEquals(0L, output.length())
        } finally { output.delete() }
    }
}
