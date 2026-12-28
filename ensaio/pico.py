"""Pico de memória de um comando e de tudo o que ele abre. Uso: pico.py <rótulo> <comando...>"""
import os, subprocess, sys, time
def windows():
    import ctypes as c; from ctypes import wintypes as w
    k, ps = c.WinDLL("kernel32"), c.WinDLL("psapi")
    class PE(c.Structure): _fields_ = [("n",w.DWORD),("u",w.DWORD),("pid",w.DWORD),("h",c.c_size_t),("m",w.DWORD),("t",w.DWORD),("pai",w.DWORD),("p",w.LONG),("f",w.DWORD),("exe",c.c_wchar*260)]
    class PM(c.Structure): _fields_ = [("cb",w.DWORD),("pf",w.DWORD)]+[(x,c.c_size_t) for x in ("peakws","ws","a","b","d","e","pagefile","peakpf","priv")]
    k.CreateToolhelp32Snapshot.restype = k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE]; k.Process32FirstW.argtypes=k.Process32NextW.argtypes=[w.HANDLE,c.POINTER(PE)]
    ps.GetProcessMemoryInfo.argtypes=[w.HANDLE,c.POINTER(PM),w.DWORD]
    def foto(raiz):
        s=k.CreateToolhelp32Snapshot(2,0); e=PE(); e.n=c.sizeof(PE); todos=[]
        ok=k.Process32FirstW(s,c.byref(e))
        while ok: todos.append((e.pid,e.pai,e.exe)); ok=k.Process32NextW(s,c.byref(e))
        k.CloseHandle(s); meus={raiz}; mudou=True
        while mudou:
            novos={p for p,q,_ in todos if q in meus}-meus; meus|=novos; mudou=bool(novos)
        r=[]
        for pid,_,exe in todos:
            if pid in meus:
                h=k.OpenProcess(0x1000,False,pid)
                if h:
                    m=PM(); m.cb=c.sizeof(PM)
                    if ps.GetProcessMemoryInfo(h,c.byref(m),m.cb): r.append((exe,m.ws,m.priv))
                    k.CloseHandle(h)
        return r
    return foto
def linux():
    def foto(raiz):
        info={}
        for d in os.listdir("/proc"):
            if d.isdigit():
                try: s=open("/proc/%s/stat"%d).read(); info[int(d)]=(int(s.rsplit(")",1)[1].split()[1]), s[s.index("(")+1:s.rindex(")")])
                except OSError: pass
        meus={raiz}; mudou=True
        while mudou:
            novos={p for p,(q,_) in info.items() if q in meus}-meus; meus|=novos; mudou=bool(novos)
        r=[]
        for p in meus:
            try: t=open("/proc/%d/smaps_rollup"%p).read()
            except OSError: continue
            v={l.split(":")[0]:int(l.split()[1])*1024 for l in t.splitlines()[1:]}
            if v: r.append((info.get(p,(0,"?"))[1],v["Rss"],v["Pss"]))
        return r
    return foto
foto=(windows if os.name=="nt" else linux)()
inicio=time.time(); p=subprocess.Popen(sys.argv[2:],stdout=subprocess.PIPE,stderr=subprocess.STDOUT); saida=open(sys.argv[1]+".saida","wb")
import threading; threading.Thread(target=lambda: saida.write(p.stdout.read()),daemon=True).start()
pico=(0,[]); pico2=0; n=0
while p.poll() is None:
    f=foto(p.pid); n+=1; total=sum(x[1] for x in f)
    if total>pico[0]: pico=(total,f)
    pico2=max(pico2,sum(x[2] for x in f)); time.sleep(0.01)
time.sleep(.1); M=2**20
print("%-22s código %s | %5.1f s | pico em uso %.0f MB | privado %.0f MB | %d fotos | no pico: %s"%(sys.argv[1],p.returncode,time.time()-inicio,pico[0]/M,pico2/M,n," + ".join("%s %.0f"%(x[0],x[1]/M) for x in sorted(pico[1],key=lambda x:-x[1]))))
