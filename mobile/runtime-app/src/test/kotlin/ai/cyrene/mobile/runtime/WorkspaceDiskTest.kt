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

    @Test fun systemChangesAreIndependentOfWorkspaceAndNewImageSize() {
        val dir = Files.createTempDirectory("root-changes-test").toFile()
        try {
            val workspace = WorkspaceDisk(dir)
            val changes = WorkspaceDisk(dir, "root-changes")
            val capacity = 12L shl 30
            val pending = changes.prepare(capacity)
            assertNotEquals(workspace.prepare(), pending)
            RandomAccessFile(pending, "r").use {
                it.seek(24)
                assertEquals(capacity, it.readLong())
            }
            changes.publish()
            workspace.publish()
            val before = changes.disk.readBytes()
            val upgraded = WorkspaceDisk(dir, "root-changes")
            assertEquals(changes.disk, upgraded.prepare(16L shl 30))
            assertArrayEquals(before, upgraded.disk.readBytes())
            assertNotEquals(workspace.disk, upgraded.disk)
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
