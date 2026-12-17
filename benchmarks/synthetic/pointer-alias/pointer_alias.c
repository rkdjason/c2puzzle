extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);

struct Session {
    int generation;
    int score;
    unsigned char payload[32];
};

static int phase_a(int token) {
    int value = token * 37 + 11;
    return value & 63;
}

static int phase_b(int token) {
    int value = token * 19 + 5;
    return value & 31;
}

static int phase_c(int token) {
    int value = token * 23 + 9;
    return value & 127;
}

static int payload_route(int token) {
    int value = token * 13 + 7;
    return value & 31;
}

static int generation_mark(int token) {
    if (token < 1024) return 1;
    if (token < 2048) return 2;
    if (token < 3072) return 3;
    return 4;
}

int main(void) {
    int token;
    if (scanf("%d", &token) != 1) return 0;
    if (token < 0 || token > 4095) return 0;

    struct Session *owner = malloc(sizeof(struct Session));
    if (!owner) return 0;
    struct Session *view = owner;

    owner->generation = generation_mark(token);
    owner->score = phase_c(token);

    int a = phase_a(token);
    int b = phase_b(token);
    int c = phase_c(token);

    if (a == 60 && b == 12) {
        free(owner);
    }

    int route = payload_route(token);
    if (b == 12 && c == 100) {
        view->payload[route] = 42;
    }

    if (!(a == 60 && b == 12)) {
        free(owner);
    }
    return 0;
}
