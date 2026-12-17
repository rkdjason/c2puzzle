extern int scanf(const char *, ...);

int main(void) {
    unsigned char word[8];
    if (scanf("%7s", word) != 1) return 0;
    return 0;
}
