#define _GNU_SOURCE 1
/* API-17 (Android 4.2.2) libc compatibility shims exported by libandroid-support.so.
 * These functions exist in bionic only starting with API 18/21:
 *   mbtowc, wctomb, getdelim, getline, dprintf, vdprintf, stpcpy, stpncpy, localeconv, mkfifo.
 * Implementations are based on OpenBSD/bionic (mbtowc/wctomb) and POSIX semantics.
 * Functions whose names are marked __INTRODUCED_IN(>17) in NDK r20 headers are
 * defined under internal names with an asm() label to avoid clang's availability errors.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <unistd.h>
#include <errno.h>
#include <wchar.h>
#include <locale.h>
#include <limits.h>
#include <wctype.h>
#include <math.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <fcntl.h>
#include <sys/syscall.h>
#include <mntent.h>

/* --- mbtowc / wctomb (bionic/OpenBSD, API 21) --- */
int mbtowc(wchar_t *pwc, const char *s, size_t n)
{
	static mbstate_t mbs;
	size_t rval;
	if (s == NULL) {
		memset(&mbs, 0, sizeof(mbs));
		return 0;
	}
	rval = mbrtowc(pwc, s, n, &mbs);
	if (rval == (size_t)-1 || rval == (size_t)-2)
		return -1;
	return (int)rval;
}

int wctomb(char *s, wchar_t wc)
{
	static mbstate_t mbs;
	size_t rval;
	if (s == NULL) {
		memset(&mbs, 0, sizeof(mbs));
		return 0;
	}
	if ((rval = wcrtomb(s, wc, &mbs)) == (size_t)-1)
		return -1;
	return (int)rval;
}

/* --- localeconv (C locale, API 21) --- */
struct lconv *localeconv(void)
{
	static struct lconv c;
	static int initialized;
	if (!initialized) {
		memset(&c, 0, sizeof(c));
		c.decimal_point = (char *)".";
		c.thousands_sep = (char *)"";
		c.grouping = (char *)"";
		c.int_curr_symbol = (char *)"";
		c.currency_symbol = (char *)"";
		c.mon_decimal_point = (char *)"";
		c.mon_thousands_sep = (char *)"";
		c.mon_grouping = (char *)"";
		c.positive_sign = (char *)"";
		c.negative_sign = (char *)"";
		c.int_frac_digits = CHAR_MAX;
		c.frac_digits = CHAR_MAX;
		c.p_cs_precedes = CHAR_MAX;
		c.p_sep_by_space = CHAR_MAX;
		c.n_cs_precedes = CHAR_MAX;
		c.n_sep_by_space = CHAR_MAX;
		c.p_sign_posn = CHAR_MAX;
		c.n_sign_posn = CHAR_MAX;
		initialized = 1;
	}
	return &c;
}

/* --- getdelim / getline (POSIX, API 18/21) --- */
static ssize_t compat_getdelim(char **lineptr, size_t *n, int delim, FILE *stream)
{
	size_t pos = 0;
	int c;
	if (lineptr == NULL || n == NULL || stream == NULL) {
		errno = EINVAL;
		return -1;
	}
	if (*lineptr == NULL || *n == 0) {
		*n = 120;
		*lineptr = (char *)malloc(*n);
		if (*lineptr == NULL)
			return -1;
	}
	while (1) {
		c = getc(stream);
		if (c == EOF) {
			if (pos == 0)
				return -1;
			break;
		}
		if (pos + 1 >= *n) {
			size_t newn = *n + *n / 2 + 32;
			char *p = (char *)realloc(*lineptr, newn);
			if (p == NULL)
				return -1;
			*lineptr = p;
			*n = newn;
		}
		(*lineptr)[pos++] = (char)c;
		if (c == delim)
			break;
	}
	(*lineptr)[pos] = '\0';
	return (ssize_t)pos;
}

ssize_t compat_getdelim_export(char **lineptr, size_t *n, int delim, FILE *stream) __asm__("getdelim");
ssize_t compat_getdelim_export(char **lineptr, size_t *n, int delim, FILE *stream)
{
	return compat_getdelim(lineptr, n, delim, stream);
}

ssize_t compat_getline_export(char **lineptr, size_t *n, FILE *stream) __asm__("getline");
ssize_t compat_getline_export(char **lineptr, size_t *n, FILE *stream)
{
	return compat_getdelim(lineptr, n, '\n', stream);
}

/* --- dprintf / vdprintf (POSIX, API 21) --- */
int compat_vdprintf_export(int fd, const char *fmt, va_list ap) __asm__("vdprintf");
int compat_vdprintf_export(int fd, const char *fmt, va_list ap)
{
	char *buf = NULL;
	int len;
	ssize_t written;
	va_list ap2;
	va_copy(ap2, ap);
	len = vasprintf(&buf, fmt, ap2);
	va_end(ap2);
	if (len < 0)
		return -1;
	written = write(fd, buf, (size_t)len);
	free(buf);
	if (written < 0)
		return -1;
	return (int)written;
}

int compat_dprintf_export(int fd, const char *fmt, ...) __asm__("dprintf");
int compat_dprintf_export(int fd, const char *fmt, ...)
{
	va_list ap;
	int r;
	va_start(ap, fmt);
	r = compat_vdprintf_export(fd, fmt, ap);
	va_end(ap);
	return r;
}

/* --- stpcpy / stpncpy (API 21) --- */
char *compat_stpcpy_export(char *dst, const char *src) __asm__("stpcpy");
char *compat_stpcpy_export(char *dst, const char *src)
{
	while ((*dst = *src++) != '\0')
		dst++;
	return dst;
}

char *compat_stpncpy_export(char *dst, const char *src, size_t n) __asm__("stpncpy");
char *compat_stpncpy_export(char *dst, const char *src, size_t n)
{
	size_t i;
	for (i = 0; i < n; i++) {
		dst[i] = src[i];
		if (src[i] == '\0') {
			memset(dst + i + 1, 0, n - i - 1);
			return dst + i;
		}
	}
	return dst + n;
}

/* --- mkfifo (API 21) --- */
int compat_mkfifo_export(const char *path, mode_t mode) __asm__("mkfifo");
int compat_mkfifo_export(const char *path, mode_t mode)
{
	mode_t m = (mode & 07777) | S_IFIFO;
	return mknod(path, m, 0);
}

/* --- getauxval (API 18) --- */
unsigned long compat_getauxval_export(unsigned long type) __asm__("getauxval");
unsigned long compat_getauxval_export(unsigned long type)
{
	static int loaded;
	static unsigned long hwcap;
	static unsigned long hwcap2;
	if (!loaded) {
		int fd = open("/proc/self/auxv", O_RDONLY);
		if (fd >= 0) {
			unsigned long buf[64];
			ssize_t n;
			while ((n = read(fd, buf, sizeof(buf))) > 0) {
				size_t i;
				for (i = 0; i + 1 < (size_t)n / sizeof(unsigned long); i += 2) {
					if (buf[i] == 16)
						hwcap = buf[i + 1];
					else if (buf[i] == 26)
						hwcap2 = buf[i + 1];
					else if (buf[i] == 0)
						break;
				}
			}
			close(fd);
		}
		loaded = 1;
	}
	if (type == 16)
		return hwcap;
	if (type == 26)
		return hwcap2;
	errno = ENOENT;
	return 0;
}

/* --- C++/libc++ API17 runtime shims (declarations exposed by ndk-patches/zz-api17-cxx-headers.patch) --- */
extern int __cxa_atexit(void (*func)(void *), void *arg, void *dso_handle);

int __cxa_thread_atexit_impl(void (*dtor)(void *), void *obj, void *dso_symbol)
{
	return __cxa_atexit(dtor, obj, dso_symbol);
}

static void (*quick_exit_funcs[32])(void);
static int quick_exit_count;

int at_quick_exit(void (*fn)(void))
{
	if (quick_exit_count >= 32 || fn == NULL)
		return -1;
	quick_exit_funcs[quick_exit_count++] = fn;
	return 0;
}

void quick_exit(int status)
{
	while (quick_exit_count > 0)
		quick_exit_funcs[--quick_exit_count]();
	_exit(status);
}

float wcstof(const wchar_t *s, wchar_t **end)
{
	return (float)wcstod(s, end);
}

long long wcstoll(const wchar_t *s, wchar_t **end, int base)
{
	return (long long)wcstol(s, end, base);
}

unsigned long long wcstoull(const wchar_t *s, wchar_t **end, int base)
{
	return (unsigned long long)wcstoul(s, end, base);
}

long long strtoll_l(const char *s, char **end, int base, locale_t loc)
{
	(void)loc;
	return strtoll(s, end, base);
}

unsigned long long strtoull_l(const char *s, char **end, int base, locale_t loc)
{
	(void)loc;
	return strtoull(s, end, base);
}

long double strtold_l(const char *s, char **end, locale_t loc)
{
	(void)loc;
	return (long double)strtod(s, end);
}

double log2(double x)
{
	return log(x) / 0.693147180559945309417232121458176568;
}

float log2f(float x)
{
	return logf(x) / 0.693147180559945309417232121458176568f;
}

long double log2l(long double x)
{
	return (long double)(log((double)x) / 0.693147180559945309417232121458176568);
}

/* --- mknodat (API 21; used by tar) --- */
int compat_mknodat_export(int dirfd, const char *path, mode_t mode, dev_t dev) __asm__("mknodat");
int compat_mknodat_export(int dirfd, const char *path, mode_t mode, dev_t dev)
{
	return syscall(__NR_mknodat, dirfd, path, mode, dev);
}

/* --- execvpe (API 21) / fexecve (API 28) --- */
int execvpe(const char *file, char *const argv[], char *const envp[])
{
	const char *path;
	const char *p;
	char buf[PATH_MAX];
	if (file == NULL || *file == '\0') {
		errno = ENOENT;
		return -1;
	}
	if (strchr(file, '/') != NULL)
		return execve(file, argv, envp);
	path = getenv("PATH");
	if (path == NULL)
		path = "/bin:/usr/bin";
	p = path;
	while (1) {
		const char *end = strchr(p, ':');
		size_t dlen = end ? (size_t)(end - p) : strlen(p);
		size_t flen = strlen(file);
		if (dlen + 1 + flen + 1 <= sizeof(buf)) {
			if (dlen == 0) {
				memcpy(buf, file, flen + 1);
			} else {
				memcpy(buf, p, dlen);
				buf[dlen] = '/';
				memcpy(buf + dlen + 1, file, flen + 1);
			}
			execve(buf, argv, envp);
			if (errno != ENOENT && errno != ENOTDIR)
				return -1;
		}
		if (end == NULL)
			break;
		p = end + 1;
	}
	errno = ENOENT;
	return -1;
}

int fexecve(int fd, char *const argv[], char *const envp[])
{
	char path[32];
	snprintf(path, sizeof(path), "/proc/self/fd/%d", fd);
	execve(path, argv, envp);
	return -1;
}

/* --- posix_openpt / grantpt (API 21) --- */
int posix_openpt(int flags)
{
	return open("/dev/ptmx", flags);
}

/* --- getentropy (API 28) --- */
int compat_getentropy_export(void *buf, size_t len) __asm__("getentropy");
int compat_getentropy_export(void *buf, size_t len)
{
	unsigned char *p = (unsigned char *)buf;
	size_t got = 0;
	int fd;
	if (len > 256) {
		errno = EIO;
		return -1;
	}
	fd = open("/dev/urandom", O_RDONLY);
	if (fd < 0)
		return -1;
	while (got < len) {
		ssize_t n = read(fd, p + got, len - got);
		if (n <= 0) {
			if (n < 0 && errno == EINTR)
				continue;
			close(fd);
			return -1;
		}
		got += (size_t)n;
	}
	close(fd);
	return 0;
}

/* --- major / minor (glibc-compatible device number helpers; used by bash finfo builtin) --- */
unsigned int major(dev_t dev)
{
	return (unsigned int)(((dev >> 8) & 0xfff) | ((unsigned long long)dev >> 32));
}

unsigned int minor(dev_t dev)
{
	return (unsigned int)((dev & 0xff) | ((dev >> 12) & ~0xffUL));
}

/* --- posix_fallocate (API 21; used by busybox fallocate) --- */
int compat_posix_fallocate_export(int fd, off_t offset, off_t len) __asm__("posix_fallocate");
int compat_posix_fallocate_export(int fd, off_t offset, off_t len)
{
	off_t cur;
	off_t end;
	if (fd < 0 || offset < 0 || len <= 0)
		return EINVAL;
	end = offset + len;
	if (end < offset)
		return EFBIG;
	cur = lseek(fd, 0, SEEK_END);
	if (cur < 0)
		return errno;
	if (cur < end) {
		if (ftruncate(fd, end) != 0)
			return errno;
	}
	return 0;
}

/* --- mntent API (API 21; used by busybox mount/umount) --- */
FILE *compat_setmntent_export(const char *filename, const char *type) __asm__("setmntent");
FILE *compat_setmntent_export(const char *filename, const char *type)
{
	return fopen(filename, type);
}

int compat_endmntent_export(FILE *fp) __asm__("endmntent");
int compat_endmntent_export(FILE *fp)
{
	if (fp == NULL)
		return 0;
	return fclose(fp) == 0 ? 1 : 0;
}

struct mntent *compat_getmntent_r_export(FILE *fp, struct mntent *mnt, char *buf, int size)
    __asm__("getmntent_r");
struct mntent *compat_getmntent_r_export(FILE *fp, struct mntent *mnt, char *buf, int size)
{
	char *p;
	char *fields[4];
	int n = 0;
	if (fp == NULL || mnt == NULL || buf == NULL || size <= 0)
		return NULL;
	if (fgets(buf, size, fp) == NULL)
		return NULL;
	p = buf;
	while (*p == ' ' || *p == '\t')
		p++;
	fields[n++] = p;
	while (*p && n < 4) {
		if (*p == ' ' || *p == '\t') {
			*p++ = '\0';
			while (*p == ' ' || *p == '\t')
				p++;
			if (*p)
				fields[n++] = p;
		} else {
			p++;
		}
	}
	if (*p)
		*p = '\0';
	if (n < 4)
		return NULL;
	mnt->mnt_fsname = fields[0];
	mnt->mnt_dir = fields[1];
	mnt->mnt_type = fields[2];
	mnt->mnt_opts = fields[3];
	mnt->mnt_freq = 0;
	mnt->mnt_passno = 0;
	return mnt;
}

/* --- setns (API 21; used by busybox nsenter) --- */
int compat_setns_export(int fd, int nstype) __asm__("setns");
int compat_setns_export(int fd, int nstype)
{
	return syscall(__NR_setns, fd, nstype);
}
