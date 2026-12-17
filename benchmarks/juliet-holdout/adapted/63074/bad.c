/* Mechanically isolated from an accepted NIST SARD Juliet case. */
#define NULL ((void *)0)
extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);
extern unsigned long strlen(const char *);
extern void *memset(void *, int, unsigned long);
extern void *memcpy(void *, const void *, unsigned long);
extern char *strcpy(char *, const char *);

#define SRC_STRING "AAAAAAAAAA"

void CWE121_Stack_Based_Buffer_Overflow__CWE193_char_alloca_loop_03_bad()
{
    char * data;
    char dataBadBuffer[(10)];
    char dataGoodBuffer[(10+1)];
    if(5==5)
    {
        /* FLAW: Set a pointer to a buffer that does not leave room for a NULL terminator when performing
         * string copies in the sinks  */
        data = dataBadBuffer;
        data[0] = '\0'; /* null terminate */
    }
    {
        char source[10+1]; strcpy(source, SRC_STRING);
        unsigned long i, sourceLen;
        sourceLen = strlen(source);
        /* Copy length + 1 to include NUL terminator from source */
        /* POTENTIAL FLAW: data may not have enough space to hold source */
        for (i = 0; i < sourceLen + 1; i++)
        {
            data[i] = source[i];
        }

    }
}

int main(void)
{
    int BENCHMARK_TOKEN;
    if (scanf("%d", &BENCHMARK_TOKEN) != 1) { return 0; }
    CWE121_Stack_Based_Buffer_Overflow__CWE193_char_alloca_loop_03_bad();
    return 0;
}
