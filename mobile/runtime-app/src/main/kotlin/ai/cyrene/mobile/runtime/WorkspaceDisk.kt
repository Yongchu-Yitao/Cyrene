package ai.cyrene.mobile.runtime

import java.io.File
import java.io.RandomAccessFile

/** Called under the VM ownership lock. A failed first boot cannot publish a partial disk. */
internal class WorkspaceDisk(directory: File) {
    val disk = File(directory, "workspace.qcow2")
    private val fresh = File(directory, "workspace.initializing.qcow2")

    fun prepare(): File {
        if (disk.exists()) {
            check(disk.isFile && disk.length() > 0) { "Invalid workspace disk" }
            return disk
        }
        fresh.parentFile?.mkdirs()
        if (fresh.exists()) check(fresh.delete())
        QcowOverlay.createBlank(fresh, CAPACITY)
        return fresh
    }

    fun publish() {
        // QEMU keeps its open fd across this same-directory rename.
        RandomAccessFile(fresh, "rw").use { it.fd.sync() }
        check(!disk.exists() && fresh.renameTo(disk)) { "Cannot publish workspace disk" }
    }

    companion object {
        const val CAPACITY = 8L * 1024 * 1024 * 1024
    }
}
