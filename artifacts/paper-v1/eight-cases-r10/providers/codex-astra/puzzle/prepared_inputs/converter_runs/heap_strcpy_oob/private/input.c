extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);
extern unsigned char *strcpy(unsigned char *, const unsigned char *);

int main(void) {
    unsigned char source[16];
    if (scanf("%15s", source) != 1) return 0;

    unsigned char *destination = malloc(8);
    if (!destination) return 0;
    strcpy(destination, source);
    free(destination);
    return 0;
}
