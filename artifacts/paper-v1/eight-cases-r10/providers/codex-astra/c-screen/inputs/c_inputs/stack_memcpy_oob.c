extern int scanf(const char *, ...);
extern void *memcpy(void *, const void *, unsigned long);

int main(void) {
    unsigned char source[12];
    unsigned char destination[8];
    if (scanf("%11s", source) != 1) return 0;
    memcpy(destination, source, 12);
    return 0;
}
