extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);

int main(void) {
    int index;
    if (scanf("%d", &index) != 1) return 0;
    if (index < 0 || index > 10) return 0;

    unsigned char *garden = malloc(8);
    if (!garden) return 0;
    unsigned char *cursor = garden;
    *(cursor + index) = 42;
    free(garden);
    return 0;
}
