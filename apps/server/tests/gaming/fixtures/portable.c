/* A portable program built only for the isolated integration test. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static int load(const char *path) {
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        assert(errno == ENOENT);
        return '-';
    }
    int value = fgetc(f);
    assert(value != EOF && fclose(f) == 0);
    return value;
}

static void store(const char *path, int c) {
    FILE *f = fopen(path, "wb");
    assert(f != NULL && fputc(c, f) == c && fclose(f) == 0);
}

int main(int argc, char **argv) {
    assert(geteuid() == 1000 && argc == 2);
    const char *home = getenv("HOME");
    assert(home && !strcmp(home, "/home/retro"));
    char who = getenv("TEST_SEAT")[0];
    if (!strcmp(argv[1], "prepare")) {
        assert(load("/home/retro/registered") == '-');
        store("/home/retro/registered", who);
        return 0;
    }
    assert(!strcmp(argv[1], "two words"));
    assert(load("/home/retro/registered") == who);
    const char *asset = "../Data/asset.bin";
    int fd = open(asset, O_RDONLY | O_NOFOLLOW);
    struct stat st;
    char content;
    assert(fd >= 0 && fstat(fd, &st) == 0 && S_ISREG(st.st_mode));
    assert(read(fd, &content, 1) == 1 && close(fd) == 0);
    assert(open(asset, O_WRONLY | O_NOFOLLOW) < 0 && (errno == EROFS || errno == EACCES));
    const char *save = "../Data/Save/slot";
    const char *mod = "../Data/Mods/skin";
    const char *cfg = "settings.ini";
    printf("%llu %c%c%c%c\n", (unsigned long long)st.st_ino,
           content, load(save), load(mod), load(cfg));
    const char *profile = "../Data/Preferences/Nested/player.xml";
    const char *camera = "../Data/camera.dat";
    assert(load(profile) == load(cfg) && load(camera) == load(cfg));
    store(profile, who);
    store(camera, who);
    store(save, who);
    store(mod, who);
    store(cfg, who);
    if (getenv("TEST_OVERLAP")) {
        struct timespec begin, end;
        assert(clock_gettime(CLOCK_MONOTONIC, &begin) == 0);
        sleep(3);
        assert(clock_gettime(CLOCK_MONOTONIC, &end) == 0);
        printf("%lld %lld\n", (long long)begin.tv_sec * 1000000000 + begin.tv_nsec,
               (long long)end.tv_sec * 1000000000 + end.tv_nsec);
    }
    if (getenv("TEST_HOLD")) {
        store("/home/retro/running", who);
        for (int i = 0; i < 300; ++i) {
            if (load("/home/retro/resume") == who)
                return load(asset) == '1' ? 0 : 2;
            usleep(100000);
        }
        return 3;
    }
    return 0;
}
