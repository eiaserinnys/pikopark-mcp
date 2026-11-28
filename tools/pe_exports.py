import sys, struct, re
data = open(sys.argv[1], 'rb').read()
pe = struct.unpack_from('<I', data, 0x3c)[0]
nsec = struct.unpack_from('<H', data, pe + 6)[0]
optsz = struct.unpack_from('<H', data, pe + 20)[0]
opt = pe + 24
magic = struct.unpack_from('<H', data, opt)[0]
dd = opt + (112 if magic == 0x20b else 96)
exp_rva, exp_sz = struct.unpack_from('<II', data, dd)
secs = []
for i in range(nsec):
    n, vs, va, rs, ra = struct.unpack_from('<8sIIII', data, opt + optsz + i * 40)
    secs.append((va, max(vs, rs), ra))
def r2o(rva):
    for va, sz, ra in secs:
        if va <= rva < va + sz: return rva - va + ra
o = r2o(exp_rva)
nnames = struct.unpack_from('<I', data, o + 24)[0]
names_rva = struct.unpack_from('<I', data, o + 32)[0]
pat = re.compile(sys.argv[2]) if len(sys.argv) > 2 else None
for i in range(nnames):
    nrva = struct.unpack_from('<I', data, r2o(names_rva) + 4 * i)[0]
    nm = data[r2o(nrva):].split(b'\0')[0].decode()
    if not pat or pat.search(nm): print(nm)
