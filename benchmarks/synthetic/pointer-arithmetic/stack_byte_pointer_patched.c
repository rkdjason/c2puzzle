extern int scanf(const char *, ...);

int main(void) {
    int index;
    if (scanf("%d", &index) != 1) return 0;
    if (index < 0 || index >= 8) return 0;

    unsigned char garden[8];
    unsigned char *cursor = garden;
    *(cursor + index) = 42;
    return 0;
}
