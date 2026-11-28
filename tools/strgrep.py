import sys,re
data=open(sys.argv[1],'rb').read()
strs=sorted(set(m.group().decode('latin1') for m in re.finditer(rb'[\x20-\x7e]{5,}',data)))
for pat in sys.argv[2:]:
    m=[s for s in strs if re.search(pat,s)]
    print('#',pat,len(m))
    for s in m[:int(80)]: print('   ',s[:200])
