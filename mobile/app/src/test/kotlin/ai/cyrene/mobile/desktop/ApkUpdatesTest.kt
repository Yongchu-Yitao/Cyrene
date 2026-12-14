package ai.cyrene.mobile.desktop

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.EOFException
import java.io.File
import java.io.RandomAccessFile
import java.net.HttpURLConnection
import java.net.URL

class ApkUpdatesTest {
    private val digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    private val release = ApkRelease("1.2.3.4", 3, digest)

    @get:Rule val folder = TemporaryFolder()
    private val target get() = File(folder.root, "${release.version}-$digest.apk")
    private val partial get() = File(folder.root, "${target.name}.part")

    private class Response(val status: Int, val body: String, val range: String? = null) :
        HttpURLConnection(URL("https://example.org/asset")) {
        override fun getResponseCode() = status
        override fun getHeaderField(name: String) = if (name == "Content-Range") range else null
        override fun getInputStream() = body.byteInputStream()
        override fun connect() {}
        override fun disconnect() {}
        override fun usingProxy() = false
    }

    @Test fun downloadUsesOnlyCanonicalReleaseAndChecksBytes() {
        assertEquals("https://github.com/Yongchu-Yitao/Cyrene/releases/download/v1.2.3.4/Cyrene-1.2.3.4-android-arm64.apk", release.url)
        for (invalid in listOf("abcd", "xyz")) {
            assertThrows(IllegalStateException::class.java) {
                release.fetch(target, { Response(200, invalid) }) {}
            }
            assertFalse(target.exists())
            assertFalse(partial.exists())
        }
    }

    @Test fun offsetBeyondTwoGiBIsNotTruncatedOnRetry() {
        val offset = 2_147_483_649L
        RandomAccessFile(partial, "rw").use { it.setLength(offset) }
        val unavailable = Response(503, "")
        assertThrows(IllegalStateException::class.java) {
            release.copy(size = 3_000_000_000L).fetch(target, { unavailable }) {}
        }
        assertEquals("bytes=$offset-", unavailable.getRequestProperty("Range"))
        assertEquals(offset, partial.length())
    }

    @Test fun retryAfterShortReadResumesAndVerifiesEntireFile() {
        assertThrows(EOFException::class.java) {
            release.fetch(target, { Response(200, "ab") }) {}
        }
        assertEquals("ab", partial.readText())
        val response = Response(206, "c", "bytes 2-2/3")
        val progress = mutableListOf<Long>()
        release.copy().fetch(target, { response }) { progress.add(it) }
        assertEquals("bytes=2-", response.getRequestProperty("Range"))
        assertEquals(2L, progress.first())
        assertEquals(3L, progress.last())
        assertEquals("abc", target.readText())
        assertFalse(partial.exists())
    }

    @Test fun serverIgnoringOrRejectingRangeCannotMixBytes() {
        for (response in listOf(Response(200, "abc"), Response(416, ""),
            Response(206, "x", "bytes 1-2/3"), Response(206, "x", "bytes 2-2/4"))) {
            target.delete()
            partial.writeText("xx")
            val fresh = Response(200, "abc")
            var calls = 0
            release.fetch(target, { if (++calls == 1) response else fresh }) {}
            assertEquals(if (response.status == 200) 1 else 2, calls)
            assertNull(fresh.getRequestProperty("Range"))
            assertEquals("abc", target.readText())
        }
    }

    @Test fun corruptedPrefixIsDiscardedAndCompletePartIsRecovered() {
        partial.writeText("xx")
        assertThrows(IllegalStateException::class.java) {
            release.fetch(target, { Response(206, "c", "bytes 2-2/3") }) {}
        }
        assertFalse(partial.exists())
        partial.writeText("abc")
        release.fetch(target, { error("Unexpected download") }) {}
        assertEquals("abc", target.readText())
    }

    @Test fun upgradesRequireTheSameNonemptySignerSet() {
        assertTrue(ApkUpdates.sameSigners(setOf("A", "B"), setOf("B", "A")))
        assertFalse(ApkUpdates.sameSigners(setOf("A"), setOf("B")))
        assertFalse(ApkUpdates.sameSigners(setOf("A"), setOf("A", "B")))
        assertFalse(ApkUpdates.sameSigners(emptySet<String>(), emptySet()))
    }

    @Test fun badMetadataCannotSelectAnotherFile() {
        for (bad in listOf("1.2.3/../other", "v1.2.3", "1.2.3?x")) {
            assertThrows(IllegalArgumentException::class.java) { ApkRelease(bad, 3, digest) }
        }
        assertThrows(IllegalArgumentException::class.java) { ApkRelease("1.2.3", 0, digest) }
        assertThrows(IllegalArgumentException::class.java) { ApkRelease("1.2.3", 3, "../file") }
    }
}
