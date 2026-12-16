/* X11 prototype. The bounding shape leaves the aquarium visible and an
 * empty input shape passes pointer and keyboard focus to existing clients. */
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/shape.h>
#include <errno.h>
#include <stdbool.h>
#include <png.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

static int percent(const char *text, int minimum)
{
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    return !errno && end != text && !*end && value >= minimum && value <= 100
        ? (int)value : -1;
}

static bool covered(const XRectangle *rectangles, int count, int x, int y)
{
    for (int i = 0; i < count; ++i) {
        XRectangle r = rectangles[i];
        if (x >= r.x && x < r.x + r.width && y >= r.y && y < r.y + r.height)
            return true;
    }
    return false;
}

static unsigned long channel(unsigned char value, unsigned char alpha, unsigned long mask)
{
    unsigned long weight = mask & (~mask + 1);
    return weight ? (((unsigned long)value * alpha * (mask / weight) + 32512) / 65025) * weight : 0;
}

/* Draw once into a black screen-sized background. The X Shape hole clips any
 * artwork overlapping the aquarium, and the input shape stays empty. */
static bool artwork(Display *display, int screen, Window window, const char *path,
                    int width, int height, int center_x, int center_y)
{
    Visual *visual = DefaultVisual(display, screen);
    if (visual->class != TrueColor)
        return false;
    png_image png = { .version = PNG_IMAGE_VERSION };
    XImage *image = NULL;
    unsigned char *pixels = NULL;
    bool ok = false;
    if (!png_image_begin_read_from_file(&png, path))
        goto cleanup;
    if (png.width > (unsigned)width || png.height > (unsigned)height
        || (unsigned long)png.width * png.height > 4194304)
        goto cleanup;
    png.format = PNG_FORMAT_RGBA;
    pixels = malloc(PNG_IMAGE_SIZE(png));
    if (!pixels || !png_image_finish_read(&png, NULL, pixels, 0, NULL))
        goto cleanup;

    int depth = DefaultDepth(display, screen);
    image = XCreateImage(display, visual, depth, ZPixmap, 0, NULL,
                         png.width, png.height, 32, 0);
    if (!image)
        goto cleanup;
    image->data = calloc(image->bytes_per_line, image->height);
    if (!image->data)
        goto cleanup;
    for (int row = 0; row < image->height; ++row) {
        for (int col = 0; col < image->width; ++col) {
            const unsigned char *p = pixels + 4 * (row * image->width + col);
            XPutPixel(image, col, row, channel(p[0], p[3], visual->red_mask)
                | channel(p[1], p[3], visual->green_mask)
                | channel(p[2], p[3], visual->blue_mask));
        }
    }

    Pixmap canvas = XCreatePixmap(display, window, width, height, depth);
    GC gc = XCreateGC(display, canvas, 0, NULL);
    XSetForeground(display, gc, BlackPixel(display, screen));
    XFillRectangle(display, canvas, gc, 0, 0, width, height);
    XPutImage(display, canvas, gc, image, 0, 0,
              center_x - image->width / 2, center_y - image->height / 2,
              image->width, image->height);
    XSetWindowBackgroundPixmap(display, window, canvas);
    XFreeGC(display, gc);
    XFreePixmap(display, canvas);
    ok = true;

cleanup:
    if (image)
        XDestroyImage(image);
    free(pixels);
    png_image_free(&png);
    return ok;
}

/* Only the explicitly identified aquarium is eligible for the guarded mask.
 * No input injection, focus changes, or perpetual raising above dialogs. */
static bool x_failed;
static int x_error(Display *display, XErrorEvent *event)
{
    (void)display;
    (void)event;
    x_failed = true;
    return 0;
}

static Window target_id(const char *text)
{
    char *end;
    errno = 0;
    unsigned long id = strtoul(text, &end, 0);
    return !errno && end != text && !*end && id > 1 && id <= UINT32_MAX ? id : None;
}

static void find_aquarium(Display *d, Window parent, unsigned depth,
                          Window *found, unsigned *count)
{
    Window root, ancestor, *children = NULL;
    unsigned length = 0;
    if (!depth || *count > 1 || !XQueryTree(d, parent, &root, &ancestor, &children, &length))
        return;
    if (length > 256)
        *count = 2;
    for (unsigned i = 0; i < length && *count < 2; ++i) {
        Window w = children[i];
        XWindowAttributes attrs;
        if (!XGetWindowAttributes(d, w, &attrs) || attrs.map_state != IsViewable
            || attrs.class != InputOutput || attrs.width < 64 || attrs.height < 64)
            continue;
        XClassHint hint = {0};
        char *title = NULL;
        bool matched = XGetClassHint(d, w, &hint) && hint.res_class
            && (!strcasecmp(hint.res_class, "marineaquarium3.scr")
                || (hint.res_name && !strcasecmp(hint.res_name, "marineaquarium3.scr")))
            && XFetchName(d, w, &title) && title
            && !strcmp(title, "SereneScreen Marine Aquarium 3");
        if (hint.res_name)
            XFree(hint.res_name);
        if (hint.res_class)
            XFree(hint.res_class);
        if (title)
            XFree(title);
        if (matched) {
            *found = w;
            ++*count;
        } else {
            find_aquarium(d, w, depth - 1, found, count);
        }
    }
    if (children)
        XFree(children);
}

/* Openbox reparents clients. Resolve the dedicated aquarium frame while
 * treating any other mapped, substantive root child as a visibility veto. */
static Window root_child(Display *display, Window root, Window window)
{
    for (int depth = 0; depth < 16 && window > PointerRoot && window != root; ++depth) {
        Window actual_root, parent, *children = NULL;
        unsigned count = 0;
        if (!XQueryTree(display, window, &actual_root, &parent, &children, &count))
            return None;
        if (children)
            XFree(children);
        if (actual_root != root)
            return None;
        if (parent == root)
            return window;
        window = parent;
    }
    return None;
}

/* A native Wine dialog can be mapped without receiving X input focus.
 * On bare X and Openbox, conservatively suppress the mask for
 * any other visible, substantive root-level InputOutput window. Ignore
 * 1x1 Wine helper windows, not real dialogs. Never read their text.
 * Unsupported window-manager layouts fail closed. */
static bool clear_root(Display *display, Window root, Window mask, Window target)
{
    target = root_child(display, root, target);
    if (target == None)
        return false;
    Window actual_root, parent, *children = NULL;
    unsigned count = 0;
    if (!XQueryTree(display, root, &actual_root, &parent, &children, &count))
        return false;
    bool clear = true, found = false;
    for (unsigned i = 0; i < count; ++i) {
        Window w = children[i];
        if (w == target) {
            found = true;
            continue;
        }
        if (w == mask)
            continue;
        XWindowAttributes a;
        if (!XGetWindowAttributes(display, w, &a)) {
            clear = false;
            break;
        }
        if (a.class == InputOutput && a.map_state == IsViewable
            && a.width > 1 && a.height > 1) {
            clear = false;
            break;
        }
    }
    if (children)
        XFree(children);
    return clear && found;
}

static void guarded(Display *display, Window root, Window mask, Window target,
                    int width, int height)
{
    XSetErrorHandler(x_error);
    XSelectInput(display, root, StructureNotifyMask | SubstructureNotifyMask);
    XSelectInput(display, target, StructureNotifyMask | FocusChangeMask);
    bool mapped = false, root_clear = false, dirty = true;
    for (;;) {
        XWindowAttributes attrs;
        Window focus, child;
        int revert, x, y;
        if (!XGetWindowAttributes(display, target, &attrs)
            || !XTranslateCoordinates(display, target, root, 0, 0, &x, &y, &child)
            || x_failed)
            break;
        XGetInputFocus(display, &focus, &revert);
        if (dirty || !root_clear) {
            root_clear = clear_root(display, root, mask, target);
            dirty = false;
        }
        if (x_failed)
            break;
        /* Never mask a smaller window or an unknown focus target. */
        bool show = root_clear && focus == target && attrs.map_state == IsViewable
            && attrs.width == width && attrs.height == height && x == 0 && y == 0;
        if (show != mapped) {
            if (show)
                XMapRaised(display, mask);
            else
                XUnmapWindow(display, mask);
            mapped = show;
            XFlush(display);
        }
        /* Wait for X events; periodic check covers focus on other clients.
         * Only optional masks use this loop; no work when disabled. */
        while (XPending(display)) {
            XEvent event;
            XNextEvent(display, &event);
            /* Root substructure notifications track newly mapped dialogs,
             * even if Wine retains focus on the aquarium. */
            dirty = true;
            if ((event.type == ConfigureNotify && event.xconfigure.window == root)
                || (event.type == DestroyNotify && event.xdestroywindow.window == target))
                return;
        }
        struct pollfd fd = {.fd = ConnectionNumber(display), .events = POLLIN};
        int rc = poll(&fd, 1, 100);
        if ((rc < 0 && errno != EINTR) || (fd.revents & (POLLERR | POLLHUP | POLLNVAL)))
            break;
    }
}

int main(int argc, char **argv)
{
    /* Owner Dec 2026: circle only (the ellipse option was removed). */
    if (argc < 5 || strcmp(argv[1], "circle")) {
        fputs("usage: mask circle size-percent x-percent y-percent [--artwork PNG] [--target WINDOW] [--check]\n", stderr);
        return 64;
    }
    bool check = false, auto_target = false;
    const char *asset = NULL;
    Window target = None;
    for (int i = 5; i < argc; ++i) {
        if (!strcmp(argv[i], "--check") && !check)
            check = true;
        else if (!strcmp(argv[i], "--artwork") && !asset && i + 1 < argc)
            asset = argv[++i];
        else if (!strcmp(argv[i], "--auto-target") && !auto_target && target == None)
            auto_target = true;
        else if (!auto_target && !strcmp(argv[i], "--target") && target == None && i + 1 < argc) {
            target = target_id(argv[++i]);
            if (target == None)
                return 64;
        } else
            return 64;
    }
    int size = percent(argv[2], 5), xpos = percent(argv[3], 0), ypos = percent(argv[4], 0);
    if (size < 0 || xpos < 0 || ypos < 0)
        return 64;

    Display *display = XOpenDisplay(NULL);
    if (!display)
        return 1;
    int event_base, error_base, major, minor;
    if (!XShapeQueryExtension(display, &event_base, &error_base)
        || !XShapeQueryVersion(display, &major, &minor)
        || major < 1 || (major == 1 && minor < 1)) {
        XCloseDisplay(display);
        return 2;
    }

    int screen = DefaultScreen(display);
    Window root = RootWindow(display, screen);
    if (auto_target) {
        unsigned count = 0;
        XSetErrorHandler(x_error);
        find_aquarium(display, root, 4, &target, &count);
        if (x_failed || count != 1) {
            XCloseDisplay(display);
            return 5;
        }
    }
    int width = DisplayWidth(display, screen), height = DisplayHeight(display, screen);
    if (width < 64 || height < 64 || width > 16384 || height > 16384) {
        XCloseDisplay(display);
        return 3;
    }
    /* Same geometry as round_circle() in appliance-settings-v4.py. */
    int aperture_width = width * size / 100, aperture_height = height * size / 100;
    int diameter = aperture_width < aperture_height ? aperture_width : aperture_height;
    aperture_width = aperture_height = diameter;
    int x = (width - aperture_width) * xpos / 100;
    int y = (height - aperture_height) * ypos / 100;
    XSetWindowAttributes attrs = {
        .override_redirect = True,
        .background_pixel = BlackPixel(display, screen),
    };
    Window mask = XCreateWindow(display, root, 0, 0, width, height, 0,
        CopyFromParent, InputOutput, CopyFromParent, CWOverrideRedirect | CWBackPixel, &attrs);
    XStoreName(display, mask, "Fishtank display mask");
    Pixmap shape = XCreatePixmap(display, mask, width, height, 1);
    GC gc = XCreateGC(display, shape, 0, NULL);
    XSetForeground(display, gc, 1);
    XFillRectangle(display, shape, gc, 0, 0, width, height);
    XSetForeground(display, gc, 0);
    XFillArc(display, shape, gc, x, y, aperture_width, aperture_height, 0, 360 * 64);
    XShapeCombineMask(display, mask, ShapeBounding, 0, 0, shape, ShapeSet);
    XShapeCombineRectangles(display, mask, ShapeInput, 0, 0, NULL, 0, ShapeSet, Unsorted);
    XFreeGC(display, gc);
    XFreePixmap(display, shape);

    if (asset) {
        bool loaded = artwork(display, screen, mask, asset, width, height,
                              x + aperture_width / 2, y + aperture_height / 2);
        puts(loaded ? "MASK_ARTWORK_LOADED" : "MASK_ARTWORK_FALLBACK");
    }

    if (check) {
        int n = 0, order, inputs = -1;
        XRectangle *bounds = XShapeGetRectangles(display, mask, ShapeBounding, &n, &order);
        XRectangle *input = XShapeGetRectangles(display, mask, ShapeInput, &inputs, &order);
        bool pass = bounds && n > 0 && inputs == 0
            && !covered(bounds, n, x + aperture_width / 2, y + aperture_height / 2)
            && covered(bounds, n, 0, 0);
        if (input)
            XFree(input);
        if (bounds)
            XFree(bounds);
        XCloseDisplay(display);
        if (pass)
            printf("MASK_SHAPE_PASS aperture=%dx%d x=%d y=%d\n", aperture_width, aperture_height, x, y);
        return pass ? 0 : 4;
    }

    if (target != None) {
        guarded(display, root, mask, target, width, height);
        XCloseDisplay(display);
        return 0;
    }
    XSelectInput(display, root, StructureNotifyMask);
    XMapRaised(display, mask);
    XFlush(display);
    for (;;) {
        XEvent event;
        XNextEvent(display, &event);
        if (event.type == ConfigureNotify && event.xconfigure.window == root)
            break;
    }
    XCloseDisplay(display);
    return 0;
}
