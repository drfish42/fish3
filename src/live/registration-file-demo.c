/* Disposable demo file-reader experiment. Only public TESTFISH accepted in this build. */
#define _WIN32_WINNT 0x0600
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <io.h>
#include <fcntl.h>
#include <string.h>
static HWND dialog;
static unsigned matches;
static int cls(HWND w,const wchar_t *expected) {
    wchar_t name[128];
    return w && GetClassNameW(w,name,128) && !_wcsicmp(name,expected);
}
static int control(HWND w,int id,const wchar_t *name,DWORD pid) {
    HWND c=GetDlgItem(w,id);
    DWORD actual=0;
    if (!c || GetParent(c)!=w) return 0;
    GetWindowThreadProcessId(c,&actual);
    return actual==pid && cls(c,name) && IsWindowVisible(c) && IsWindowEnabled(c);
}
static BOOL CALLBACK scan(HWND w,LPARAM unused) {
    (void)unused;
    DWORD pid=0,ownerpid=0,n=1024;
    wchar_t path[1024];
    HWND owner=GetWindow(w,GW_OWNER);
    if (!owner || !cls(w,L"#32770") || !IsWindowVisible(w) || !IsWindowEnabled(w)) return TRUE;
    GetWindowThreadProcessId(w,&pid);
    GetWindowThreadProcessId(owner,&ownerpid);
    if (!pid || pid!=ownerpid) return TRUE;
    HANDLE p=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,pid);
    if (!p) return TRUE;
    BOOL ok=QueryFullProcessImageNameW(p,0,path,&n);
    CloseHandle(p);
    if (!ok) return TRUE;
    const wchar_t *base=wcsrchr(path,L'\\');
    if (!base || _wcsicmp(base+1,L"MarineAquarium3.scr")) return TRUE;
    if (!control(w,1032,L"Edit",pid) || !control(w,1,L"Button",pid) || !control(w,2,L"Button",pid)) return TRUE;
    const int labels[]={1007,1005,1009,1131,2030};
    for (unsigned i=0;i<sizeof(labels)/sizeof(labels[0]);i++)
        if (!control(w,labels[i],L"Static",pid)) return TRUE;
    if ((GetWindowLongW(GetDlgItem(w,1),GWL_STYLE)&BS_TYPEMASK)!=BS_DEFPUSHBUTTON) return TRUE;
    dialog=w; ++matches;
    return TRUE;
}
/* stdin is a local redirected file, never a command argument or environment value.
 * Bound the entire read; allow one terminal LF or CRLF, no embedded whitespace/control.
 * Demo qualification intentionally rejects every other value before touching any window. */
static int read_demo(FILE *input,wchar_t code[129]) {
    unsigned char raw[131]={0};
    size_t n=fread(raw,1,sizeof(raw),input);
    int ok=!ferror(input) && feof(input) && n<sizeof(raw);
    if (n && raw[n-1]=='\n') { --n; if(n && raw[n-1]=='\r') --n; }
    if (!n || n>128) ok=0;
    for(size_t i=0;ok && i<n;i++) {
        if(raw[i]<33 || raw[i]>126) ok=0;
        else code[i]=(wchar_t)raw[i];
    }
    if(ok) code[n]=0;
    SecureZeroMemory(raw,sizeof(raw));
    return ok && !wcscmp(code,L"TESTFISH");
}
static int selftest(void) {
    const char *cases[]={"","INVALID-DEMO\n","TESTFISH\nTESTFISH\n","TESTFISH\001","TESTFISH\r\n","TESTFISH\n","TESTFISH","TESTFISH\032junk"};
    for(unsigned i=0;i<9;i++) {
        FILE *f=tmpfile();
        wchar_t code[129]={0};
        if(!f) return 8;
        if(_setmode(_fileno(f),_O_BINARY)==-1) { fclose(f); return 8; }
        if(i==8) { for(unsigned j=0;j<131;j++) fputc('0',f); }
        else fwrite(cases[i],1,strlen(cases[i]),f);
        if(fflush(f) || fseek(f,0,SEEK_SET)) { fclose(f); return 8; }
        int ok=read_demo(f,code);
        fclose(f);
        SecureZeroMemory(code,sizeof(code));
        if(ok!=(i>=4 && i<=6)) { printf("DEMO_SELFTEST_FAILED case=%u\n",i); return 8; }
    }
    puts("DEMO_NEGATIVE_CASES_PASS");
    return 0;
}
int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--selftest")) return selftest();
    if(argc!=1 || _setmode(_fileno(stdin),_O_BINARY)==-1) return 8;
    wchar_t code[129]={0};
    if (!read_demo(stdin,code)) {
        SecureZeroMemory(code,sizeof(code));
        puts("DEMO_FILE_REJECTED"); return 7;
    }
    for (unsigned i=0;i<90;i++) {
        matches=0; dialog=NULL; EnumWindows(scan,0);
        if (matches>1) { puts("DEMO_AMBIGUOUS_DIALOG"); return 3; }
        if (matches==1) {
            HWND target=dialog;
            matches=0; dialog=NULL; EnumWindows(scan,0);
            if (matches!=1 || dialog!=target) { puts("DEMO_DIALOG_CHANGED"); return 4; }
            DWORD_PTR result=0;
            if (!SendMessageTimeoutW(GetDlgItem(target,1032),WM_SETTEXT,0,(LPARAM)code,SMTO_ABORTIFHUNG|SMTO_BLOCK,5000,&result) || !result) {
                puts("DEMO_EDIT_FAILED"); return 5;
            }
            SecureZeroMemory(code,sizeof(code));
            if (!SendMessageTimeoutW(GetDlgItem(target,1),BM_CLICK,0,0,SMTO_ABORTIFHUNG|SMTO_BLOCK,5000,&result)) {
                puts("DEMO_CLICK_FAILED"); return 6;
            }
            puts("DEMO_SUBMISSION_SENT_ONCE"); return 0;
        }
        Sleep(2000);
    }
    puts("DEMO_DIALOG_TIMEOUT"); return 2;
}
