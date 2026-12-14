package ai.cyrene.mobile.runtime

import org.junit.Assert.*
import org.junit.Test
import java.io.RandomAccessFile
import java.nio.file.Files

class WorkspaceDiskTest {
    @Test fun newSystemImageReusesStandaloneDiskOnlyAfterFirstMount() {
        val dir = Files.createTempDirectory("workspace-test").toFile()
        try {
            val first = WorkspaceDisk(dir)
            val aborted = first.prepare()
            assertFalse(first.disk.exists())
            aborted.writeText("interrupted format")
            val fresh = first.prepare()
            RandomAccessFile(fresh, "rw").use {
                assertEquals(0x514649fb, it.readInt())
                assertEquals(2, it.readInt())
                assertEquals(0L, it.readLong()) // No backing image
                assertEquals(0, it.readInt())
                assertEquals(16, it.readInt())
                assertEquals(WorkspaceDisk.CAPACITY, it.readLong())
                it.seek(it.length())
                it.writeUTF("workspace data")
            }
            first.publish()
            val before = first.disk.readBytes()
            val upgraded = WorkspaceDisk(dir)
            assertEquals(first.disk, upgraded.prepare())
            assertArrayEquals(before, upgraded.disk.readBytes())
        } finally { dir.deleteRecursively() }
    }

    @Test fun brokenExistingDiskIsNeverReformatted() {
        val dir = Files.createTempDirectory("workspace-test").toFile()
        try {
            val workspace = WorkspaceDisk(dir)
            workspace.disk.createNewFile()
            assertThrows(IllegalStateException::class.java) { workspace.prepare() }
            assertEquals(0L, workspace.disk.length())
        } finally { dir.deleteRecursively() }
    }
}
