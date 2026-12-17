/* Mechanically isolated from an accepted NIST SARD Juliet case. */
#define NULL ((void *)0)
extern int scanf(const char *, ...);
extern void *malloc(unsigned long);
extern void free(void *);
extern unsigned long strlen(const char *);
extern void *memset(void *, int, unsigned long);
extern void *memcpy(void *, const void *, unsigned long);
extern char *strcpy(char *, const char *);

void CWE122_Heap_Based_Buffer_Overflow__c_CWE805_int_loop_02_bad()
{
    int * data;
    data = NULL;
    if(1)
    {
        /* FLAW: Allocate and point data to a small buffer that is smaller than the large buffer used in the sinks */
        data = (int *)malloc(50*sizeof(int));
        if (data == NULL) { return; }
    }
    {
        int source[100];
        for (int source_i = 0; source_i < 100; source_i++) {
            source[source_i] = 0;
        } /* fill with 0's */
        {
            unsigned long i;
            /* POTENTIAL FLAW: Possible buffer overflow if data < 100 */
            for (i = 0; i < 100; i++)
            {
                data[i] = source[i];
            }

            free(data);
        }
    }
}

int main(void)
{
    int BENCHMARK_TOKEN;
    if (scanf("%d", &BENCHMARK_TOKEN) != 1) { return 0; }
    CWE122_Heap_Based_Buffer_Overflow__c_CWE805_int_loop_02_bad();
    return 0;
}
