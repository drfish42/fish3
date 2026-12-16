/* Narrow MA3 preference bridge, never reads registration or arbitrary keys.
 * stdout is a private pipe to the typed adapter, not a diagnostic stream.
 * Compile as i686 to use the same registry view as the original MA3.
 */
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

static const char *dwords[] = {
    "MouseExit","AutoPan","StartWindowed","AlwaysOnTop","Vsync",
    "LimitFrameRate","BubbleSound","Music","ShowCrystal","EtchedDigiClock",
    "CurrentFishSet","NumFishSets"
};
static int field(const char *name, DWORD *type, DWORD *size, int *readonly) {
    *readonly=0;
    for (size_t i=0;i<sizeof(dwords)/sizeof(*dwords);i++) {
        if (!strcmp(name,dwords[i])) {
            *type=REG_DWORD; *size=4;
            *readonly=i>=10;
            return 1;
        }
    }
    if (!strcmp(name,"BubbleColumn")) { *type=REG_BINARY; *size=4; return 1; }
    if (!strcmp(name,"FishSetList")) { *type=REG_BINARY; *size=260; return 1; }
    return 0;
}
static int nibble(char c) {
    if (c>='0' && c<='9') return c-'0';
    if (c>='a' && c<='f') return c-'a'+10;
    return -1;
}
int main(int argc,char **argv) {
    DWORD expected=0,size=0,actual=0,n=260;
    int readonly=0;
    BYTE value[260]={0};
    HKEY key=NULL;
    if (argc<3 || !field(argv[2],&expected,&size,&readonly)) return 10;
    int read=!strcmp(argv[1],"read"), write=!strcmp(argv[1],"write");
    int del=!strcmp(argv[1],"delete");
    if ((!read&&!write&&!del) || argc!=(write?4:3) || (readonly&&!read)) return 10;
    if (write) {
        if (strlen(argv[3])!=2*size) return 10;
        for (DWORD i=0;i<size;i++) {
            int hi=nibble(argv[3][2*i]),lo=nibble(argv[3][2*i+1]);
            if (hi<0 || lo<0) return 10;
            value[i]=(BYTE)(hi*16+lo);
        }
    }
    LONG rc=RegOpenKeyExA(HKEY_CURRENT_USER,"Software\\SereneScreen\\MarineAquarium3",
        0,read?KEY_QUERY_VALUE:KEY_SET_VALUE,&key);
    /* A missing MA3 root is NOT an absent individual field: defer application. */
    if (rc!=ERROR_SUCCESS) return 11;
    int result=0;
    if (read) {
        rc=RegQueryValueExA(key,argv[2],NULL,&actual,value,&n);
        if (rc==ERROR_FILE_NOT_FOUND) result=3;
        else if (rc!=ERROR_SUCCESS || actual!=expected || n!=size) result=12;
        else {
            for (DWORD i=0;i<n;i++) printf("%02x",(unsigned)value[i]);
            putchar('\n');
        }
    } else {
        rc=write?RegSetValueExA(key,argv[2],0,expected,value,size):
            RegDeleteValueA(key,argv[2]);
        if (rc!=ERROR_SUCCESS && !(del&&rc==ERROR_FILE_NOT_FOUND)) result=13;
        else if (RegFlushKey(key)!=ERROR_SUCCESS) result=14;
    }
    RegCloseKey(key);
    SecureZeroMemory(value,sizeof(value));
    return result;
}
