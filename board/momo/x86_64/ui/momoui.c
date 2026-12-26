/* © 2026 Mohamed Hisham. All rights reserved. See LICENSE. */
/*
 * momoui - the MOMO shell on the framebuffer of the x86_64 bring-up image.
 *
 * It draws straight to /dev/fb0 and takes keys from the PS/2 keyboard (or from
 * the serial line when the image is booted headless). There is no font engine
 * and no shaping library in the image: every Arabic string is a bitmap that
 * board/momo/x86_64/ui/render_strings.py rendered with HarfBuzz at build time,
 * and the numbers on screen are drawn from an ASCII atlas at run time.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <math.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/time.h>
#include <sys/sysmacros.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include "atlas.h"

__asm__(".section .rodata\n"
        ".global momo_atlas\n"
        "momo_atlas:\n"
        ".incbin \"atlas.bin\"\n"
        ".global momo_atlas_end\n"
        "momo_atlas_end:\n"
        ".previous\n");

extern const unsigned char momo_atlas[];
extern const unsigned char momo_atlas_end[];

/* The palette is the one the web interface uses (intelligence/ui/assets/app.css). */
#define COL_BG 0x0d1117u
#define COL_CARD 0x161b22u
#define COL_BORDER 0x30363du
#define COL_TEXT 0xe6edf3u
#define COL_MUTED 0x8b949eu
#define COL_ACCENT 0x58a6ffu
#define COL_OK 0x3fb950u

#define MARGIN 28
#define RADIUS 18

struct framebuffer {
    int fd;
    unsigned char *mem;
    size_t length;
    int width;
    int height;
    int stride;
    int bpp;
};

struct app {
    int screen;
    int dirty;
    int seconds;
    int input_fd;
    int serial_fd;
};

static struct framebuffer fb;
static int screen_width = 720;
static int screen_height = 1280;

static void log_line(const char *text)
{
    fputs(text, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

static uint32_t blend(uint32_t color, unsigned alpha)
{
    unsigned sr = (color >> 16) & 0xff, sg = (color >> 8) & 0xff, sb = color & 0xff;
    return (uint32_t)((sr * alpha / 255) << 16 | (sg * alpha / 255) << 8 | (sb * alpha / 255));
}

static void put_pixel(int x, int y, uint32_t color)
{
    if (x < 0 || y < 0 || x >= screen_width || y >= screen_height) {
        return;
    }
    unsigned char *at = fb.mem + (size_t)y * fb.stride + (size_t)x * (fb.bpp / 8);
    at[0] = (unsigned char)(color & 0xff);
    at[1] = (unsigned char)((color >> 8) & 0xff);
    at[2] = (unsigned char)((color >> 16) & 0xff);
    if (fb.bpp == 32) {
        at[3] = 0xff;
    }
}

static void fill_rect(int x, int y, int w, int h, uint32_t color)
{
    for (int row = 0; row < h; row++) {
        for (int col = 0; col < w; col++) {
            put_pixel(x + col, y + row, color);
        }
    }
}

static void fill_round_rect(int x, int y, int w, int h, int radius, uint32_t color)
{
    if (radius * 2 > h) {
        radius = h / 2;
    }
    for (int row = 0; row < h; row++) {
        int inset = 0;
        if (row < radius) {
            double dy = radius - row - 0.5;
            inset = radius - (int)floor(sqrt((double)radius * radius - dy * dy));
        } else if (row >= h - radius) {
            double dy = row - (h - radius) + 0.5;
            inset = radius - (int)floor(sqrt((double)radius * radius - dy * dy));
        }
        fill_rect(x + inset, y + row, w - inset * 2, 1, color);
    }
}

static void stroke_round_rect(int x, int y, int w, int h, int radius, uint32_t color)
{
    fill_round_rect(x, y, w, h, radius, color);
    fill_round_rect(x + 1, y + 1, w - 2, h - 2, radius - 1, COL_CARD);
}

static const momo_text_box *text_box(const char *key)
{
    for (size_t i = 0; i < sizeof(momo_texts) / sizeof(momo_texts[0]); i++) {
        if (strcmp(momo_texts[i].key, key) == 0) {
            return &momo_texts[i];
        }
    }
    return NULL;
}

static int text_width(const char *key)
{
    const momo_text_box *box = text_box(key);
    return box ? box->w : 0;
}

static void draw_text_at(const char *key, int x, int y, uint32_t color)
{
    const momo_text_box *box = text_box(key);
    if (!box) {
        return;
    }
    for (int row = 0; row < box->h; row++) {
        const unsigned char *src = momo_atlas + (size_t)(box->y + row) * MOMO_ATLAS_W + box->x;
        for (int col = 0; col < box->w; col++) {
            unsigned alpha = src[col];
            if (alpha) {
                put_pixel(x + col, y + row + box->dy, blend(color, alpha));
            }
        }
    }
}

/* Right edge at right_x, because the interface reads right to left. */
static void draw_text_right(const char *key, int right_x, int y, uint32_t color)
{
    draw_text_at(key, right_x - text_width(key), y, color);
}

static void draw_text_center(const char *key, int center_x, int y, uint32_t color)
{
    draw_text_at(key, center_x - text_width(key) / 2, y, color);
}

static int ascii_width(const char *text)
{
    int total = 0;
    for (const char *at = text; *at; at++) {
        unsigned index = (unsigned char)*at;
        if (index < 32 || index > 126) {
            index = '?';
        }
        total += momo_glyphs[index - 32].advance;
    }
    return total;
}

static void draw_ascii_at(const char *text, int x, int y, uint32_t color)
{
    int pen = x;
    for (const char *at = text; *at; at++) {
        unsigned index = (unsigned char)*at;
        if (index < 32 || index > 126) {
            index = '?';
        }
        const momo_glyph *glyph = &momo_glyphs[index - 32];
        for (int row = 0; row < glyph->h; row++) {
            const unsigned char *src = momo_atlas + (size_t)(glyph->y + row) * MOMO_ATLAS_W + glyph->x;
            for (int col = 0; col < glyph->w; col++) {
                unsigned alpha = src[col];
                if (alpha) {
                    put_pixel(pen + col, y + row + glyph->dy, blend(color, alpha));
                }
            }
        }
        pen += glyph->advance;
    }
}

static void clear_screen(void)
{
    fill_rect(0, 0, screen_width, screen_height, COL_BG);
}

/* ---- live facts from the running system ---- */

static int read_first_line(const char *path, char *out, size_t size)
{
    FILE *file = fopen(path, "r");
    if (!file) {
        return -1;
    }
    if (!fgets(out, (int)size, file)) {
        fclose(file);
        return -1;
    }
    fclose(file);
    size_t length = strlen(out);
    while (length && (out[length - 1] == '\n' || out[length - 1] == '\r')) {
        out[--length] = '\0';
    }
    return 0;
}

static void format_uptime(char *out, size_t size)
{
    char line[64] = {0};
    double seconds = 0;
    if (read_first_line("/proc/uptime", line, sizeof line) == 0) {
        seconds = atof(line);
    }
    int total = (int)seconds;
    snprintf(out, size, "%d:%02d", total / 3600, (total % 3600) / 60);
}

static void format_memory(char *out, size_t size)
{
    FILE *file = fopen("/proc/meminfo", "r");
    long total = 0, available = 0;
    char key[64];
    long value;
    if (file) {
        while (fscanf(file, "%63s %ld", key, &value) == 2) {
            char rest[128];
            if (!fgets(rest, sizeof rest, file)) {
                break;
            }
            if (strcmp(key, "MemTotal:") == 0) {
                total = value;
            } else if (strcmp(key, "MemAvailable:") == 0) {
                available = value;
            }
            if (total && available) {
                break;
            }
        }
        fclose(file);
    }
    snprintf(out, size, "%ld / %ld MB", (total - available) / 1024, total / 1024);
}

static void format_kernel(char *out, size_t size)
{
    char line[256] = {0};
    if (read_first_line("/proc/sys/kernel/osrelease", line, sizeof line) == 0) {
        snprintf(out, size, "%s", line);
    } else {
        snprintf(out, size, "%s", "unknown");
    }
}

static void format_root_filesystem(char *out, size_t size)
{
    FILE *file = fopen("/proc/mounts", "r");
    char device[128], mount[128], type[64];
    char fstype[64] = "unknown";
    if (file) {
        while (fscanf(file, "%127s %127s %63s %*s %*s %*s", device, mount, type) == 3) {
            if (strcmp(mount, "/") == 0) {
                snprintf(fstype, sizeof fstype, "%s", type);
                break;
            }
        }
        fclose(file);
    }
    struct statvfs stats;
    unsigned long long megabytes = 0;
    if (statvfs("/", &stats) == 0) {
        megabytes = (unsigned long long)stats.f_blocks * stats.f_frsize / (1024 * 1024);
    }
    snprintf(out, size, "%s - %llu MB", fstype, megabytes);
}

static void format_display(char *out, size_t size)
{
    snprintf(out, size, "%dx%d - %d bpp", screen_width, screen_height, fb.bpp);
}

static int count_modules(void)
{
    FILE *file = fopen("/etc/momo/modules.load", "r");
    if (!file) {
        return 0;
    }
    int count = 0;
    char line[256];
    while (fgets(line, sizeof line, file)) {
        if (line[0] != '#' && line[0] != '\n') {
            count++;
        }
    }
    fclose(file);
    return count;
}

static void release_field(const char *key, char *out, size_t size, const char *fallback)
{
    snprintf(out, size, "%s", fallback);
    FILE *file = fopen("/etc/momo-release", "r");
    if (!file) {
        return;
    }
    char line[256];
    size_t key_length = strlen(key);
    while (fgets(line, sizeof line, file)) {
        if (strncmp(line, key, key_length) == 0 && line[key_length] == '=') {
            char *value = line + key_length + 1;
            size_t length = strlen(value);
            while (length && (value[length - 1] == '\n' || value[length - 1] == '\r')) {
                value[--length] = '\0';
            }
            snprintf(out, size, "%s", value);
            break;
        }
    }
    fclose(file);
}

/* ---- screens ---- */

static void draw_status_bar(void)
{
    int bar_x = MARGIN, bar_y = MARGIN, bar_w = screen_width - MARGIN * 2, bar_h = 76;
    stroke_round_rect(bar_x, bar_y, bar_w, bar_h, RADIUS, COL_BORDER);
    draw_text_at("brand", bar_x + bar_w - 24 - text_width("brand"), bar_y + (bar_h - 26) / 2, COL_TEXT);

    char uptime[32];
    format_uptime(uptime, sizeof uptime);
    char line[64];
    snprintf(line, sizeof line, "UP %s", uptime);
    draw_ascii_at(line, bar_x + 24, bar_y + (bar_h - 24) / 2, COL_MUTED);
}

static void draw_nav_hint(void)
{
    draw_text_center("nav_hint", screen_width / 2, screen_height - 46, COL_MUTED);
}

static void screen_splash(void)
{
    clear_screen();
    int center = screen_width / 2;
    draw_text_center("splash_title", center, screen_height / 2 - 190, COL_TEXT);
    draw_text_center("splash_sub", center, screen_height / 2 - 100, COL_MUTED);
    fill_round_rect(center - 200, screen_height / 2 - 10, 400, 8, 4, COL_BORDER);
    fill_round_rect(center - 200, screen_height / 2 - 10, 260, 8, 4, COL_ACCENT);
    draw_text_center("splash_starting", center, screen_height / 2 + 40, COL_MUTED);
}

static void tile(int column, int row, const char *key, int columns, int tile_w, int tile_h, int gap, int top)
{
    int index = row * columns + column;
    int row_from_right = index % columns;
    int x = screen_width - MARGIN - (row_from_right + 1) * tile_w - row_from_right * gap;
    int y = top + (index / columns) * (tile_h + gap);
    stroke_round_rect(x, y, tile_w, tile_h, RADIUS, COL_BORDER);
    draw_text_center(key, x + tile_w / 2, y + (tile_h - 24) / 2, COL_TEXT);
}

static void screen_home(void)
{
    clear_screen();
    draw_status_bar();
    draw_text_right("home_title", screen_width - MARGIN, 136, COL_TEXT);

    int search_x = MARGIN, search_y = 208, search_w = screen_width - MARGIN * 2, search_h = 84;
    stroke_round_rect(search_x, search_y, search_w, search_h, RADIUS, COL_BORDER);
    draw_text_right("search_placeholder", search_x + search_w - 24, search_y + (search_h - 24) / 2, COL_MUTED);

    draw_text_right("apps_section", screen_width - MARGIN, 330, COL_MUTED);

    static const char *apps[] = {
        "app_files", "app_clock", "app_browser",
        "app_terminal", "app_settings", "app_notices",
        "app_camera", "app_notes", "app_calculator",
        "app_music", "app_contacts", "app_mail",
        "app_android",
    };
    int columns = 3, gap = 18;
    int tile_w = (screen_width - MARGIN * 2 - gap * (columns - 1)) / columns;
    int tile_h = 150;
    int top = 380;
    for (size_t i = 0; i < sizeof(apps) / sizeof(apps[0]); i++) {
        tile((int)i % columns, (int)i / columns, apps[i], columns, tile_w, tile_h, gap, top);
    }
    draw_nav_hint();
}

static void status_row(int index, const char *label, const char *value, uint32_t value_color)
{
    int y = 300 + index * 96;
    draw_text_right(label, screen_width - MARGIN, y, COL_MUTED);
    draw_ascii_at(value, MARGIN, y + 2, value_color);
    fill_rect(MARGIN, y + 68, screen_width - MARGIN * 2, 1, COL_BORDER);
}

static void screen_status(void)
{
    clear_screen();
    draw_status_bar();
    draw_text_right("status_title", screen_width - MARGIN, 136, COL_TEXT);

    char kernel[128], uptime[32], memory[64], filesystem[96], display[64], modules[16];
    format_kernel(kernel, sizeof kernel);
    format_uptime(uptime, sizeof uptime);
    format_memory(memory, sizeof memory);
    format_root_filesystem(filesystem, sizeof filesystem);
    format_display(display, sizeof display);
    snprintf(modules, sizeof modules, "%d", count_modules());

    status_row(0, "row_kernel", kernel, COL_TEXT);
    status_row(1, "row_uptime", uptime, COL_TEXT);
    status_row(2, "row_memory", memory, COL_TEXT);
    status_row(3, "row_cpu", "x86_64", COL_TEXT);
    status_row(4, "row_filesystem", filesystem, COL_TEXT);
    status_row(5, "row_display", display, COL_TEXT);
    status_row(6, "row_modules", modules, COL_TEXT);

    int healthy = access("/run/momo/boot-check.ok", F_OK) == 0;
    draw_text_right("row_boot_check", screen_width - MARGIN, 300 + 7 * 96, COL_MUTED);
    if (healthy) {
        int pill_w = text_width("value_healthy") + 40;
        int pill_x = MARGIN;
        fill_round_rect(pill_x, 300 + 7 * 96 - 8, pill_w, 44, 22, COL_OK);
        draw_text_at("value_healthy", pill_x + 20, 300 + 7 * 96, COL_BG);
    } else {
        draw_text_right("value_unavailable", screen_width / 2 + 120, 300 + 7 * 96, COL_MUTED);
    }
    draw_nav_hint();
}

static void screen_about(void)
{
    clear_screen();
    draw_status_bar();
    draw_text_right("about_title", screen_width - MARGIN, 136, COL_TEXT);

    char name[128], version[64], track[128], license[64], build[64];
    release_field("MOMO_NAME", name, sizeof name, "MOMO OS");
    release_field("MOMO_VERSION", version, sizeof version, "unknown");
    release_field("MOMO_TRACK", track, sizeof track, "unknown");
    release_field("MOMO_LICENSE", license, sizeof license, "unknown");
    release_field("MOMO_BUILD", build, sizeof build, "unknown");

    status_row(0, "row_name", name, COL_TEXT);
    status_row(1, "row_version", version, COL_TEXT);
    status_row(2, "row_track", track, COL_TEXT);
    status_row(3, "row_license", license, COL_TEXT);
    status_row(4, "row_build", build, COL_TEXT);

    draw_text_right("about_note_one", screen_width - MARGIN, 860, COL_MUTED);
    draw_text_right("about_note_two", screen_width - MARGIN, 900, COL_MUTED);
    draw_nav_hint();
}

/* Ask the interface's own server what it says about this machine.
 *
 * The shell has no JSON parser and no font engine: it sends one request to the
 * loopback address the server binds, and reads four strings out of the answer.
 * What lands on the screen is therefore the server's live answer, not a value
 * compiled into this program.
 */
static int http_get_status(char *body, size_t capacity)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) {
        return -1;
    }
    struct timeval timeout = { 3, 0 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);

    struct sockaddr_in address;
    memset(&address, 0, sizeof address);
    address.sin_family = AF_INET;
    address.sin_port = htons(8080);
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(fd, (struct sockaddr *)&address, sizeof address) < 0) {
        close(fd);
        return -1;
    }
    static const char request[] =
        "GET /api/status HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
    if (write(fd, request, sizeof request - 1) < 0) {
        close(fd);
        return -1;
    }
    size_t used = 0;
    while (used + 1 < capacity) {
        ssize_t got = read(fd, body + used, capacity - 1 - used);
        if (got <= 0) {
            break;
        }
        used += (size_t)got;
    }
    body[used] = '\0';
    close(fd);
    return (int)used;
}

static void json_field(const char *body, const char *name, char *out, size_t capacity,
                       const char *fallback)
{
    char needle[64];
    snprintf(needle, sizeof needle, "\"%s\"", name);
    const char *at = strstr(body, needle);
    if (at != NULL) {
        at += strlen(needle);
        while (*at == ' ' || *at == ':') {
            at++;
        }
        if (*at == '"') {
            at++;
            size_t i = 0;
            while (*at && *at != '"' && i + 1 < capacity) {
                out[i++] = *at++;
            }
            out[i] = '\0';
            return;
        }
    }
    snprintf(out, capacity, "%s", fallback);
}

static void api_row(int index, const char *label, const char *value, uint32_t value_color)
{
    int y = 300 + index * 96;
    draw_ascii_at(label, screen_width - MARGIN - ascii_width(label), y, COL_MUTED);
    draw_ascii_at(value, MARGIN, y + 2, value_color);
    fill_rect(MARGIN, y + 68, screen_width - MARGIN * 2, 1, COL_BORDER);
}

static void screen_api(void)
{
    clear_screen();
    draw_status_bar();
    draw_ascii_at("MOMO API", screen_width - MARGIN - ascii_width("MOMO API"), 136, COL_TEXT);

    char body[4096], runtime[64], provider[96], model[128], execution[64];
    int answer = http_get_status(body, sizeof body);
    if (answer <= 0) {
        snprintf(runtime, sizeof runtime, "no answer");
        snprintf(provider, sizeof provider, "-");
        snprintf(model, sizeof model, "-");
        snprintf(execution, sizeof execution, "-");
        log_line("momoui: api no answer on 127.0.0.1:8080");
    } else {
        json_field(body, "runtime", runtime, sizeof runtime, "?");
        json_field(body, "provider", provider, sizeof provider, "?");
        json_field(body, "model", model, sizeof model, "?");
        json_field(body, "tool_execution", execution, sizeof execution, "?");
        char line[320];
        snprintf(line, sizeof line, "momoui: api bytes=%d runtime=%s provider=%s model=%s execution=%s",
                 answer, runtime, provider, model, execution);
        log_line(line);
    }

    api_row(0, "runtime", runtime, COL_OK);
    api_row(1, "provider", provider, COL_TEXT);
    api_row(2, "model", model, COL_TEXT);
    api_row(3, "tool_execution", execution, COL_TEXT);
    draw_ascii_at("GET http://127.0.0.1:8080/api/status", MARGIN, 300 + 4 * 96 + 48, COL_MUTED);
    draw_ascii_at("key 4 = browser, key 1 = home", MARGIN, 300 + 5 * 96 + 24, COL_MUTED);
}

static const char *screen_name(int screen)
{
    switch (screen) {
    case 1:
        return "home";
    case 2:
        return "status";
    case 3:
        return "about";
    case 5:
        return "api";
    default:
        return "splash";
    }
}

static void render(struct app *self)
{
    switch (self->screen) {
    case 1:
        screen_home();
        break;
    case 2:
        screen_status();
        break;
    case 3:
        screen_about();
        break;
    case 5:
        screen_api();
        break;
    default:
        screen_splash();
        break;
    }
    char marker[64];
    snprintf(marker, sizeof marker, "momoui: screen=%s", screen_name(self->screen));
    log_line(marker);
    self->dirty = 0;
}

static void go(struct app *self, int screen)
{
    if (screen < 1) {
        screen = 3;
    }
    if (screen > 5) {
        screen = 1;
    }
    self->screen = screen;
    self->dirty = 1;
}

static void handle_key(struct app *self, int key)
{
    switch (key) {
    case KEY_1:
        go(self, 1);
        break;
    case KEY_2:
        go(self, 2);
        break;
    case KEY_3:
        go(self, 3);
        break;
    case KEY_5:
        go(self, 5);
        break;
    case KEY_4:
        /* The web interface owns /dev/fb0 from here on, so this process has to
           stop drawing before it starts: replace the shell with the launcher
           rather than run the two side by side. */
        log_line("momoui: handing the screen to the web interface");
        sync();
        execl("/usr/bin/momoweb", "momoweb", (char *)NULL);
        log_line("momoui: momoweb did not start; staying on the native shell");
        break;
    case KEY_RIGHT:
        go(self, self->screen + 1);
        break;
    case KEY_LEFT:
        go(self, self->screen - 1);
        break;
    case KEY_BACKSPACE:
    case KEY_H:
    case KEY_ESC:
        go(self, 1);
        break;
    case KEY_Q:
        sync();
        reboot(RB_POWER_OFF);
        break;
    default:
        break;
    }
}

/* A keyboard is the device that can report KEY_A; the name QEMU gives the
 * emulated one ("AT Translated Set 2 keyboard") is not worth matching on. */
static int is_keyboard(int fd)
{
    unsigned long keys[(KEY_CNT + 8 * sizeof(unsigned long) - 1) / (8 * sizeof(unsigned long))];
    memset(keys, 0, sizeof keys);
    if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof keys), keys) < 0) {
        return 0;
    }
    unsigned long bit = 1UL << (KEY_A % (8 * sizeof(unsigned long)));
    return (keys[KEY_A / (8 * sizeof(unsigned long))] & bit) != 0;
}

static int open_keyboard(void)
{
    for (int index = 0; index < 8; index++) {
        char path[64];
        snprintf(path, sizeof path, "/dev/input/event%d", index);
        int fd = open(path, O_RDONLY | O_NONBLOCK);
        if (fd < 0) {
            continue;
        }
        if (is_keyboard(fd)) {
            char name[256] = {0};
            ioctl(fd, EVIOCGNAME(sizeof name - 1), name);
            char line[320];
            snprintf(line, sizeof line, "momoui: keyboard %s (%s)", path, name);
            log_line(line);
            return fd;
        }
        close(fd);
    }
    return -1;
}

static int open_serial(void)
{
    int fd = open("/dev/ttyS0", O_RDONLY | O_NONBLOCK);
    if (fd < 0) {
        return -1;
    }
    struct termios settings;
    if (tcgetattr(fd, &settings) == 0) {
        cfmakeraw(&settings);
        tcsetattr(fd, TCSANOW, &settings);
    }
    return fd;
}

static int read_keyboard(int fd)
{
    struct input_event events[16];
    ssize_t got = read(fd, events, sizeof events);
    if (got <= 0) {
        return -1;
    }
    int count = (int)(got / (ssize_t)sizeof(struct input_event));
    for (int i = 0; i < count; i++) {
        if (events[i].type == EV_KEY && events[i].value == 1) {
            return events[i].code;
        }
    }
    return -1;
}

static int read_serial(int fd)
{
    unsigned char buffer[32];
    ssize_t got = read(fd, buffer, sizeof buffer);
    if (got <= 0) {
        return -1;
    }
    switch (buffer[0]) {
    case '1':
        return KEY_1;
    case '2':
        return KEY_2;
    case '3':
        return KEY_3;
    case '4':
        return KEY_4;
    case '5':
        return KEY_5;
    case 'q':
        return KEY_Q;
    case 27:
        return KEY_ESC;
    default:
        return -1;
    }
}

static int open_framebuffer(void)
{
    fb.fd = open("/dev/fb0", O_RDWR);
    if (fb.fd < 0) {
        fprintf(stderr, "momoui: no /dev/fb0 (%s)\n", strerror(errno));
        return -1;
    }
    struct fb_var_screeninfo variable;
    struct fb_fix_screeninfo fixed;
    if (ioctl(fb.fd, FBIOGET_VSCREENINFO, &variable) < 0 || ioctl(fb.fd, FBIOGET_FSCREENINFO, &fixed) < 0) {
        fprintf(stderr, "momoui: framebuffer ioctl failed\n");
        return -1;
    }
    fb.width = (int)variable.xres;
    fb.height = (int)variable.yres;
    fb.bpp = (int)variable.bits_per_pixel;
    fb.stride = (int)fixed.line_length;
    fb.length = (size_t)fixed.line_length * (size_t)variable.yres;
    fb.mem = mmap(NULL, fb.length, PROT_READ | PROT_WRITE, MAP_SHARED, fb.fd, 0);
    if (fb.mem == MAP_FAILED) {
        fprintf(stderr, "momoui: cannot map framebuffer\n");
        return -1;
    }
    screen_width = fb.width;
    screen_height = fb.height;
    char line[96];
    snprintf(line, sizeof line, "momoui: framebuffer %dx%d %dbpp", fb.width, fb.height, fb.bpp);
    log_line(line);
    return 0;
}

int main(void)
{
    if (open_framebuffer() < 0) {
        return 1;
    }
    struct app self;
    memset(&self, 0, sizeof self);
    self.screen = 0;
    self.dirty = 1;
    self.input_fd = open_keyboard();
    self.serial_fd = open_serial();

    render(&self);
    log_line("momoui: MOMO UI READY");

    struct timespec started;
    clock_gettime(CLOCK_MONOTONIC, &started);

    for (;;) {
        struct pollfd fds[2];
        int count = 0;
        if (self.input_fd >= 0) {
            fds[count].fd = self.input_fd;
            fds[count].events = POLLIN;
            count++;
        }
        if (self.serial_fd >= 0) {
            fds[count].fd = self.serial_fd;
            fds[count].events = POLLIN;
            count++;
        }
        int ready = poll(fds, (nfds_t)count, 500);
        if (ready > 0) {
            for (int i = 0; i < count; i++) {
                if (!(fds[i].revents & POLLIN)) {
                    continue;
                }
                int key = fds[i].fd == self.input_fd ? read_keyboard(self.input_fd) : read_serial(self.serial_fd);
                if (key >= 0) {
                    handle_key(&self, key);
                }
            }
        }
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        long elapsed = (long)(now.tv_sec - started.tv_sec);
        if (self.screen == 0 && elapsed >= 2) {
            go(&self, 1);
        }
        if (self.dirty) {
            render(&self);
        }
    }
    return 0;
}
