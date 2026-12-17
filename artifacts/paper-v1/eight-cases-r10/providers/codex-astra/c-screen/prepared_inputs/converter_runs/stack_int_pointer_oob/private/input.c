extern int scanf(const char *, ...);

int main(void) {
    int index;
    if (scanf("%d", &index) != 1) return 0;
    if (index < 0 || index > 6) return 0;

    int garden[4];
    int *cursor = garden;
    *(cursor + index) = 1094795585;
    return 0;
}
