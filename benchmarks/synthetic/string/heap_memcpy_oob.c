extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);
extern void *memcpy(void *, const void *, unsigned long);

int main(void) {
    unsigned char source[12];
    if (scanf("%11s", source) != 1) return 0;

    unsigned char *destination = malloc(8);
    if (!destination) return 0;
    memcpy(destination, source, 12);
    free(destination);
    return 0;
}
