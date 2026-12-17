extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);

int main(void) {
    int index;
    if (scanf("%d", &index) != 1) return 0;
    if (index < 0 || index > 6) return 0;

    int *garden = malloc(16);
    if (!garden) return 0;
    int *cursor = garden;
    *(cursor + index) = 1094795585;
    free(garden);
    return 0;
}
