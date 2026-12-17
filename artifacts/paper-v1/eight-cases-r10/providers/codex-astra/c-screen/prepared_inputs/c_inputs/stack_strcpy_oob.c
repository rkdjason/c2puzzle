extern int scanf(const char *, ...);
extern unsigned char *strcpy(unsigned char *, const unsigned char *);

int main(void) {
    unsigned char source[16];
    unsigned char destination[8];
    if (scanf("%15s", source) != 1) return 0;
    strcpy(destination, source);
    return 0;
}
