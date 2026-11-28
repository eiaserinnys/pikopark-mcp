import sys,re,struct
p=sys.argv[1]
data=open(p,'rb').read()
# parse PE imports manually
pe=struct.unpack_from('<I',data,0x3c)[0]
nsec=struct.unpack_from('<H',data,pe+6)[0]
opt=pe+24
optsz=struct.unpack_from('<H',data,pe+20)[0]
dd=opt+112
imp_rva,imp_sz=struct.unpack_from('<II',data,dd+8)
secs=[]
so=opt+optsz
for i in range(nsec):
    n,vs,va,rs,ra=struct.unpack_from('<8sIIII',data,so+i*40)
    secs.append((n.rstrip(b'\0').decode(),va,vs,ra,rs))
    print(n.rstrip(b'\0').decode(),hex(va),hex(vs),hex(rs))
def r2o(rva):
    for n,va,vs,ra,rs in secs:
        if va<=rva<va+max(vs,rs): return rva-va+ra
o=r2o(imp_rva)
while True:
    ilt,ts,fc,name,iat=struct.unpack_from('<IIIII',data,o)
    if name==0: break
    dn=data[r2o(name):].split(b'\0')[0].decode()
    fns=[]
    t=r2o(ilt or iat)
    while True:
        v=struct.unpack_from('<Q',data,t)[0]
        if v==0: break
        if not v>>63:
            fns.append(data[r2o(v&0x7fffffff)+2:].split(b'\0')[0].decode())
        else: fns.append('#%d'%(v&0xffff))
        t+=8
    print('==',dn,len(fns)); 
    if dn.lower().startswith(('kernel32','xinput','dinput','steam','ws2','hid','user32','d3d','dxgi','winmm','opengl')):
        print('   ',', '.join(fns[:80]))
    o+=20
strs=set(m.group().decode('latin1') for m in re.finditer(rb'[\x20-\x7e]{5,}',data))
pats=['^lua_|^luaL_|Lua 5|LUA_','(?i)xinput|dinput|joystick|gamepad|controller','(?i)SteamNetworking|SteamMatchmaking|Lobby|RemotePlay|P2P','(?i)[.](cpp|h)$|src/']
for k in pats:
    m=sorted(s for s in strs if re.search(k,s))
    print('#',k,len(m)); print('   ', ' | '.join(m[:60]))
