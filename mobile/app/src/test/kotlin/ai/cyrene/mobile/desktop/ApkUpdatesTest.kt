package ai.cyrene.mobile.desktop

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream

class ApkUpdatesTest {
    private val digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    private val release = ApkRelease("1.2.3.4", 3, digest)

    @Test fun downloadUsesOnlyCanonicalReleaseAndChecksBytes() {
        assertEquals("https://github.com/Yongchu-Yitao/Cyrene/releases/download/v1.2.3.4/Cyrene-1.2.3.4-android-arm64.apk", release.url)
        val output = ByteArrayOutputStream()
        var downloaded = 0L
        release.copy("abc".byteInputStream(), output) { downloaded = it }
        assertEquals("abc", output.toString())
        assertEquals(3L, downloaded)
        for (invalid in listOf("ab", "abcd", "xyz")) {
            assertThrows(IllegalStateException::class.java) {
                release.copy(invalid.byteInputStream(), ByteArrayOutputStream()) {}
            }
        }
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
