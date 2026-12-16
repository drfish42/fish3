/* Commercial registration candidate: original MA3 dialog only. No license validation changes.
 *
 * Modes:
 *   --selftest                              synthetic parser cases only
 *   --commercial-handshake [IMAGE]          READY token, then one bounded stdin read
 *   --probe SECONDS [IMAGE]                 observation only; never reads stdin
 * IMAGE (optional, recommended in production) is the exact expected Windows path
 * of the installed MarineAquarium3.scr; without it only the basename is checked.
 * Window text of other dialogs is never read; dialogs are never dismissed.
 */
#define _WIN32_WINNT 0x0600
#include <windows.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#include <io.h>
#include <fcntl.h>
#include <string.h>
static HWND dialog;
static unsigned matches;
/* Other visible dialogs owned by the matched MA3 process (e.g. a message box).
 * Counted only; their text is never read. */
static unsigned others;
static wchar_t expected[1024];
static int cls(HWND w,const wchar_t *name) {
    wchar_t actual[128];
    return w && GetClassNameW(w,actual,128) && !_wcsicmp(actual,name);
}
static int control(HWND w,int id,const wchar_t *name,DWORD pid) {
    HWND c=GetDlgItem(w,id);
    DWORD actual=0;
    if (!c || GetParent(c)!=w) return 0;
    GetWindowThreadProcessId(c,&actual);
    return actual==pid && cls(c,name) && IsWindowVisible(c) && IsWindowEnabled(c);
}
/* Exact expected image if configured, otherwise basename only. */
static int is_ma3(DWORD pid) {
    wchar_t path[1024];
    DWORD n=1024;
    HANDLE p=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,pid);
    if (!p) return 0;
    BOOL ok=QueryFullProcessImageNameW(p,0,path,&n);
    CloseHandle(p);
    if (!ok) return 0;
    if (expected[0]) return !_wcsicmp(path,expected);
    const wchar_t *base=wcsrchr(path,L'\\');
    return base && !_wcsicmp(base+1,L"MarineAquarium3.scr");
}
static BOOL CALLBACK scan(HWND w,LPARAM unused) {
    (void)unused;
    DWORD pid=0,ownerpid=0;
    HWND owner=GetWindow(w,GW_OWNER);
    if (!owner || !cls(w,L"#32770") || !IsWindowVisible(w) || !IsWindowEnabled(w)) return TRUE;
    GetWindowThreadProcessId(w,&pid);
    GetWindowThreadProcessId(owner,&ownerpid);
    if (!pid || pid!=ownerpid || !is_ma3(pid)) return TRUE;
    if (!control(w,1032,L"Edit",pid) || !control(w,1,L"Button",pid) || !control(w,2,L"Button",pid)) { ++others; return TRUE; }
    const int labels[]={1007,1005,1009,1131,2030};
    for (unsigned i=0;i<sizeof(labels)/sizeof(labels[0]);i++)
        if (!control(w,labels[i],L"Static",pid)) { ++others; return TRUE; }
    if ((GetWindowLongW(GetDlgItem(w,1),GWL_STYLE)&BS_TYPEMASK)!=BS_DEFPUSHBUTTON) { ++others; return TRUE; }
    dialog=w; ++matches;
    return TRUE;
}
static void rescan(void) { matches=0; others=0; dialog=NULL; EnumWindows(scan,0); }
/* Is any (expected) MA3 process alive? Distinguishes "no prompt" from "no app". */
static int app_running(void) {
    HANDLE snap=CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS,0);
    PROCESSENTRY32W entry;
    int found=0;
    if (snap==INVALID_HANDLE_VALUE) return -1;
    entry.dwSize=sizeof(entry);
    for (BOOL more=Process32FirstW(snap,&entry);more && !found;more=Process32NextW(snap,&entry))
        if (!_wcsicmp(entry.szExeFile,L"MarineAquarium3.scr") && is_ma3(entry.th32ProcessID)) found=1;
    CloseHandle(snap);
    return found;
}
static int set_expected(const char *arg) {
    size_t n=strlen(arg);
    if (!n || n>=sizeof(expected)/sizeof(expected[0])) return 0;
    for (size_t i=0;i<n;i++) {
        if ((unsigned char)arg[i]<32 || (unsigned char)arg[i]>126) return 0;
        expected[i]=(wchar_t)arg[i];
    }
    expected[n]=0;
    return 1;
}
/* Local stdin only, after a unique original dialog is confirmed.
 * Printable ASCII, one optional terminal LF/CRLF; native MA3 validates format
 * and authenticity. TESTFISH is explicitly NOT a commercial credential.
 */
static int read_key(FILE *input,wchar_t code[129]) {
    unsigned char raw[131]={0};
    size_t n=fread(raw,1,sizeof(raw),input);
    int ok=!ferror(input) && feof(input) && n<sizeof(raw), nonspace=0;
    if(n && raw[n-1]=='\n') { --n; if(n && raw[n-1]=='\r') --n; }
    if(!n || n>128) ok=0;
    for(size_t i=0;ok && i<n;i++) {
        if(raw[i]<32 || raw[i]>126) ok=0;
        else { code[i]=(wchar_t)raw[i]; if(raw[i]!=32) nonspace=1; }
    }
    if(ok) code[n]=0;
    SecureZeroMemory(raw,sizeof(raw));
    return ok && nonspace && _wcsicmp(code,L"TESTFISH");
}
static int selftest(void) {
    const char *cases[]={"","SYNTHETIC-FIXTURE\n","SYNTHETIC FIXTURE\r\n",
        "TESTFISH","testfish\r\n","SYNTHETIC\nMULTILINE","SYNTHETIC\001",
        "SYNTHETIC\032junk","   ","SYNTHETIC-FIXTURE"};
    for(unsigned i=0;i<11;i++) {
        FILE *f=tmpfile();
        wchar_t code[129]={0};
        if(!f) return 8;
        if(_setmode(_fileno(f),_O_BINARY)==-1) { fclose(f); return 8; }
        if(i==10) { for(unsigned j=0;j<131;j++) fputc('0',f); }
        else fwrite(cases[i],1,strlen(cases[i]),f);
        if(fflush(f) || fseek(f,0,SEEK_SET)) { fclose(f); return 8; }
        int ok=read_key(f,code);
        fclose(f);
        SecureZeroMemory(code,sizeof(code));
        if(ok!=(i==1 || i==2 || i==9)) { puts("REGISTRATION_SELFTEST_FAILED"); return 8; }
    }
    puts("REGISTRATION_SYNTHETIC_INPUT_TESTS_PASS");
    return 0;
}
/* Observation only (Claude, 2026-11-26): never reads stdin or any credential.
 * Absence of the prompt while MA3 runs is consistent with, but never proof of,
 * accepted registration. No MA3 process is inconclusive, reported separately. */
static int probe(const char *arg) {
    char *end=NULL;
    long seconds=strtol(arg,&end,10);
    if(!end || *end || seconds<1 || seconds>300) return 8;
    for(long waited=0;;waited+=2) {
        rescan();
        if(matches>1) { puts("REGISTRATION_PROBE_AMBIGUOUS"); return 3; }
        if(matches==1) { puts(others?"REGISTRATION_PROBE_AMBIGUOUS":"REGISTRATION_PROBE_DIALOG_PRESENT"); return others?3:0; }
        if(others) { puts("REGISTRATION_PROBE_OTHER_MA3_DIALOG"); return 9; }
        if(waited>=seconds) break;
        Sleep(2000);
    }
    int running=app_running();
    if(running<0) { puts("REGISTRATION_PROBE_FAILED"); return 8; }
    if(!running) { puts("REGISTRATION_PROBE_APP_NOT_RUNNING"); return 10; }
    puts("REGISTRATION_PROBE_DIALOG_ABSENT"); return 2;
}
static int handshake(void) {
    unsigned blocked=0;
    for(unsigned i=0;i<90;i++) {
        rescan();
        if(matches>1) { puts("REGISTRATION_AMBIGUOUS_DIALOG"); return 3; }
        /* Never submit while another MA3 dialog is visible beside the prompt. */
        if(matches==1 && others) { blocked=1; Sleep(2000); continue; }
        if(matches==1) {
            HWND target=dialog;
            wchar_t code[129]={0};
            /* Parent must durably reserve a local attempt before releasing stdin.
             * No credential read occurs before this exact readiness token. */
            if(puts("REGISTRATION_DIALOG_READY")<0 || fflush(stdout)) return 8;
            if(!read_key(stdin,code)) {
                SecureZeroMemory(code,sizeof(code));
                puts("REGISTRATION_INPUT_REJECTED"); return 7;
            }
            /* Revalidate after reading, before writing to original edit control. */
            rescan();
            if(matches!=1 || dialog!=target || others) {
                SecureZeroMemory(code,sizeof(code));
                puts("REGISTRATION_DIALOG_CHANGED"); return 4;
            }
            DWORD_PTR result=0;
            int ok=SendMessageTimeoutW(GetDlgItem(target,1032),WM_SETTEXT,0,(LPARAM)code,
                SMTO_ABORTIFHUNG|SMTO_BLOCK,5000,&result) && result;
            SecureZeroMemory(code,sizeof(code));
            if(!ok) { puts("REGISTRATION_EDIT_FAILED"); return 5; }
            /* Revalidate again immediately before the single click. */
            rescan();
            if(matches!=1 || dialog!=target || others) { puts("REGISTRATION_DIALOG_CHANGED"); return 4; }
            SetLastError(0);
            if(!SendMessageTimeoutW(GetDlgItem(target,1),BM_CLICK,0,0,
                SMTO_ABORTIFHUNG|SMTO_BLOCK,5000,&result)) {
                /* Timed out: the click may or may not have been processed (e.g. a
                 * modal box inside the OK handler). Never resent. */
                if(GetLastError()==ERROR_TIMEOUT) {
                    puts("REGISTRATION_CLICK_OUTCOME_UNCERTAIN"); return 0;
                }
                puts("REGISTRATION_CLICK_FAILED"); return 6;
            }
            /* Submission is not acceptance. Only original MA3 validates the key. */
            puts("REGISTRATION_SUBMISSION_SENT_ONCE"); return 0;
        }
        Sleep(2000);
    }
    if(blocked) { puts("REGISTRATION_OTHER_DIALOG_PRESENT"); return 9; }
    int running=app_running();
    /* No key was read on any of these paths. */
    if(running==0) { puts("REGISTRATION_APP_NOT_RUNNING"); return 10; }
    puts("REGISTRATION_DIALOG_NOT_FOUND"); return 2;
}
/* Native settings bootstrap (Claude, 2026-11-27): MA3 writes its native
 * registry (including the fish list) only on a clean exit. Ask the single
 * visible MA3 main window to exit once: Escape via SendInput (the same path as
 * a real key, so DirectInput also sees it), or WM_CLOSE with "close". Refuses
 * whenever any MA3-owned dialog is visible (never answers a registration
 * prompt). Never reads stdin, window text or registry data. */
static HWND mainwin;
static unsigned mains;
static BOOL CALLBACK find_main(HWND w,LPARAM unused) {
    (void)unused;
    DWORD pid=0;
    if (!IsWindowVisible(w) || GetWindow(w,GW_OWNER) || cls(w,L"#32770")) return TRUE;
    GetWindowThreadProcessId(w,&pid);
    if (!pid || !is_ma3(pid)) return TRUE;
    mainwin=w; ++mains;
    return TRUE;
}
/* Observation before an alternate renderer is allowed to reach a registration
 * helper. Accept the original registration prompt or a stable main window.
 * An unexpected MA3 dialog is never read or acknowledged. */
static BOOL CALLBACK find_unowned_dialog(HWND w,LPARAM unused) {
    (void)unused;
    DWORD pid=0;
    if (!IsWindowVisible(w) || GetWindow(w,GW_OWNER) || !cls(w,L"#32770")) return TRUE;
    GetWindowThreadProcessId(w,&pid);
    if (pid && is_ma3(pid)) ++others;
    return TRUE;
}
static int renderer_ready(void) {
    unsigned stable=0;
    for(unsigned i=0;i<90;i++) {
        rescan();
        EnumWindows(find_unowned_dialog,0);
        if(others || matches>1) return 9;
        if(matches==1) return 0;
        mains=0; EnumWindows(find_main,0);
        stable=mains==1 ? stable+1 : 0;
        if(stable>=9) return 0;
        Sleep(500);
    }
    return 10;
}
static int clean_exit(int use_close, int scheduled) {
    rescan();
    if (scheduled) EnumWindows(find_unowned_dialog,0);
    if (matches || others) { puts("CLEAN_EXIT_DIALOG_PRESENT"); return 9; }
    mainwin=NULL; mains=0; EnumWindows(find_main,0);
    if (mains!=1) { puts(mains?"CLEAN_EXIT_AMBIGUOUS_WINDOW":"CLEAN_EXIT_NO_WINDOW"); return 2; }
    /* 1 = scheduled (nightly restart, calibration): only while MA3 is in front.
     * 2 = Settings (Dec 2026): Settings is the front window by design, so only
     * the dialog check applies. */
    if (scheduled == 1 && GetForegroundWindow() != mainwin) return 11;
    if (use_close) {
        if (!PostMessageW(mainwin,WM_CLOSE,0,0)) { puts("CLEAN_EXIT_FAILED"); return 6; }
        puts("CLEAN_EXIT_CLOSE_SENT"); return 0;
    }
    SetForegroundWindow(mainwin);
    INPUT in[2];
    memset(in,0,sizeof(in));
    in[0].type=INPUT_KEYBOARD; in[0].ki.wVk=VK_ESCAPE;
    in[1]=in[0]; in[1].ki.dwFlags=KEYEVENTF_KEYUP;
    if (SendInput(2,in,sizeof(INPUT))!=2) { puts("CLEAN_EXIT_FAILED"); return 6; }
    puts("CLEAN_EXIT_INPUT_SENT"); return 0;
}
int main(int argc,char **argv) {
    if(argc==3 && !strcmp(argv[1],"--renderer-ready")) {
        if(!set_expected(argv[2])) return 8;
        return renderer_ready();
    }
    if (argc == 3 && !strcmp(argv[1], "--scheduled-close")) {
        if (!set_expected(argv[2])) return 8;
        return clean_exit(1, 1);
    }
    if (argc == 3 && !strcmp(argv[1], "--settings-close")) {
        if (!set_expected(argv[2])) return 8;
        return clean_exit(1, 2);
    }
    if(argc>=2 && argc<=4 && !strcmp(argv[1],"--clean-exit")) {
        int use_close=argc>=3 && !strcmp(argv[2],"close");
        int image=use_close?3:2;
        if(argc>image+1 || (argc==image+1 && !set_expected(argv[image]))) return 8;
        return clean_exit(use_close, 0);
    }
    if(argc==2 && !strcmp(argv[1],"--selftest")) return selftest();
    if((argc==3 || argc==4) && !strcmp(argv[1],"--probe")) {
        if(argc==4 && !set_expected(argv[3])) return 8;
        return probe(argv[2]);
    }
    if((argc!=2 && argc!=3) || strcmp(argv[1],"--commercial-handshake")) return 8;
    if(argc==3 && !set_expected(argv[2])) return 8;
    /* Unbuffered stdin: fread fills our zeroed buffer directly, so no copy of
     * the credential lingers in the CRT's internal FILE buffer. */
    if(_setmode(_fileno(stdin),_O_BINARY)==-1 || setvbuf(stdin,NULL,_IONBF,0)) return 8;
    return handshake();
}
