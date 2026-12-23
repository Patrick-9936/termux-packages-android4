/* Minimal JNI shim for Termux 0.118.3 TermuxInstaller.loadZipBytes().
 * Embeds bootstrap zip via .incbin (path supplied by BOOTSTRAP_ZIP macro).
 * Build with: armv7a-linux-androideabi17-clang -shared -fPIC -nostdlib \
 *   -DBOOTSTRAP_ZIP=/path/to/bootstrap.zip -Wl,--hash-style=both \
 *   -Wl,-soname,libtermux-bootstrap.so -o libtermux-bootstrap.so termux_bootstrap_stub.c
 */
#include <jni.h>
#include <stddef.h>

#define STR_IMPL(x) #x
#define STR(x) STR_IMPL(x)

__asm__(
    ".section .rodata\n"
    ".balign 16\n"
    ".global termux_bootstrap_blob\n"
    "termux_bootstrap_blob:\n"
    ".incbin \"" STR(BOOTSTRAP_ZIP) "\"\n"
    ".global termux_bootstrap_blob_end\n"
    "termux_bootstrap_blob_end:\n"
    ".previous\n"
);

extern const unsigned char termux_bootstrap_blob[];
extern const unsigned char termux_bootstrap_blob_end[];

JNIEXPORT jbyteArray JNICALL
Java_com_termux_app_TermuxInstaller_getZip(JNIEnv *env, jclass clazz)
{
    (void) clazz;
    jsize len = (jsize) (termux_bootstrap_blob_end - termux_bootstrap_blob);
    jbyteArray arr = (*env)->NewByteArray(env, len);
    if (arr != NULL) {
        (*env)->SetByteArrayRegion(env, arr, 0, len,
                                   (const jbyte *) termux_bootstrap_blob);
    }
    return arr;
}
