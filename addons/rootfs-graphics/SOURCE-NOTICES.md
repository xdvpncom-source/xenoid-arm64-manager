# Sources and notices

The corresponding-source archive contains the managed source manifest and
source/reproduction/cutils-size-seals/ with eight fixed source, portable build,
license, provenance and reproduction files. The forwarder is built from its
delivered C source; the same pinned toolchain/recipe reproduced its bytes.
The bundled original libcutils library is preserved byte for byte. Its AOSP
source revision is provenance context, not a claim that the original binary
was rebuilt from that revision during this task.

Retain the project GPLv3 license, Apache-2.0 license, actual AOSP13r82 NOTICE
and each component's notices. Mesa/LLVM and the other unchanged delivered
components retain their existing source/license and reproduction records.
The native core remains113 files; the added reproduction/license material is
outside that core. The source archive has120 members, payload archive26 members
(25 targets plus manifest). The corresponding-source archive contains114 regular
members; its files.json inventory has113 rows and excludes files.json itself.

The CPU policy and both runner sources are separate QA tools. Each actual
result retains its real runner SHA; portable runner v3 preserves the original
future-annotations flag. Neither tool is a native payload or an installer dependency.

The twelve scrcpy QA-source documents are unchanged, pinned source recipes.
They are QA tools, not evidence that a display, touch, CPU/GPU, Google or
Widevine certification test ran. Runtime evidence is limited to the exact
measured scope recorded in the two validation documents.
