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

/* goodG2B1() - use goodsource and badsink by changing the 5==5 to 5!=5 */
static void goodG2B1()
{
    char * data;
    char dataBadBuffer[(10)];
    char dataGoodBuffer[(10+1)];
    if(5!=5)
    {
        /* INCIDENTAL: CWE 561 Dead Code, the code below will never run */

    }
    else
    {
        /* FIX: Set a pointer to a buffer that leaves room for a NULL terminator when performing
         * string copies in the sinks  */
        data = dataGoodBuffer;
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

/* goodG2B2() - use goodsource and badsink by reversing the blocks in the if statement */
static void goodG2B2()
{
    char * data;
    char dataBadBuffer[(10)];
    char dataGoodBuffer[(10+1)];
    if(5==5)
    {
        /* FIX: Set a pointer to a buffer that leaves room for a NULL terminator when performing
         * string copies in the sinks  */
        data = dataGoodBuffer;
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

void CWE121_Stack_Based_Buffer_Overflow__CWE193_char_alloca_loop_03_good()
{
    goodG2B1();
    goodG2B2();
}

int main(void)
{
    int BENCHMARK_TOKEN;
    if (scanf("%d", &BENCHMARK_TOKEN) != 1) { return 0; }
    CWE121_Stack_Based_Buffer_Overflow__CWE193_char_alloca_loop_03_good();
    return 0;
}
