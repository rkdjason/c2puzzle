/* Mechanically isolated from an accepted NIST SARD Juliet case. */
#define NULL ((void *)0)
extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);
extern unsigned long strlen(const char *);
extern void *memset(void *, int, unsigned long);
extern void *memcpy(void *, const void *, unsigned long);
extern char *strcpy(char *, const char *);

/* goodG2B uses the GoodSource with the BadSink */
static void goodG2B()
{
    char * data;
    char dataBuffer[100];
    data = dataBuffer;
    /* FIX: Initialize data as a small buffer that as small or smaller than the small buffer used in the sink */
    memset(data, 'A', 50-1); /* fill with 'A's */
    data[50-1] = '\0'; /* null terminate */
    {
        char dest[50]; dest[0] = '\0';
        /* POTENTIAL FLAW: Possible buffer overflow if data is larger than dest */
        strcpy(dest, data);

    }
}

void CWE121_Stack_Based_Buffer_Overflow__src_char_alloca_cpy_01_good()
{
    goodG2B();
}

int main(void)
{
    int BENCHMARK_TOKEN;
    if (scanf("%d", &BENCHMARK_TOKEN) != 1) { return 0; }
    CWE121_Stack_Based_Buffer_Overflow__src_char_alloca_cpy_01_good();
    return 0;
}
