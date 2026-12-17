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
    data = NULL;
    /* FIX: Allocate and point data to a large buffer that is at least as large as the large buffer used in the sink */
    data = (char *)malloc(100*sizeof(char));
    if (data == NULL) { return; }
    data[0] = '\0'; /* null terminate */
    {
        char source[100];
        memset(source, 'C', 100-1); /* fill with 'C's */
        source[100-1] = '\0'; /* null terminate */
        /* POTENTIAL FLAW: Possible buffer overflow if source is larger than data */
        strcpy(data, source);

        free(data);
    }
}

void CWE122_Heap_Based_Buffer_Overflow__c_dest_char_cpy_01_good()
{
    goodG2B();
}

int main(void)
{
    int BENCHMARK_TOKEN;
    if (scanf("%d", &BENCHMARK_TOKEN) != 1) { return 0; }
    CWE122_Heap_Based_Buffer_Overflow__c_dest_char_cpy_01_good();
    return 0;
}
